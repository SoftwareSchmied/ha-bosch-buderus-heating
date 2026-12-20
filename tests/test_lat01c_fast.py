"""LAT01 C: "Fast reads (10 s)" of a K40/MX400 local access."""

from __future__ import annotations

import itertools
import json
from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating.configuration import (
    LOCAL_FAST_LIMIT,
    ConfigurationError,
    local_fast_choice,
    read_local_fast,
    validate_local_fast,
)
from custom_components.bosch_buderus_heating.configuration_changes import (
    configuration_changes,
)
from custom_components.bosch_buderus_heating.entity_use import (
    PathUse,
    shows_local_reading,
)
from custom_components.bosch_buderus_heating.local_api.catalog import (
    ReadRequest,
    make_request,
    request_for_path,
)
from custom_components.bosch_buderus_heating.local_budget import (
    LocalReadBudget,
    ReadTrack,
)
from custom_components.bosch_buderus_heating.local_fast import (
    DISABLED,
    NO_ENTITY,
    NOT_ELIGIBLE,
    NOT_SHOWN,
    path_eligible,
    path_reason,
    propose,
    shows_local,
)
from custom_components.bosch_buderus_heating.local_polling import (
    service as service_module,
)
from custom_components.bosch_buderus_heating.local_polling.capacity import (
    FAST_LIMIT_PERCENT,
    FAST_WARN_PERCENT,
    fast_estimate,
    fast_extra,
    fast_verdict,
    needed_starts,
)
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    Freshness,
    ResourceInventory,
)
from custom_components.bosch_buderus_heating.local_polling.policy import (
    CLASSES,
    FAST_LIMIT,
    FAST_PERIOD,
    PERIODS,
    PollClass,
    fast_eligible,
)
from custom_components.bosch_buderus_heating.local_polling.storage import (
    schedule_state,
)
from custom_components.bosch_buderus_heating.local_read import ReadResult, ReadState
from custom_components.bosch_buderus_heating.observations import pair_for_path
from tests.test_local_budget import Clock
from tests.test_local_polling import history, success
from tests.test_local_probe import CONTEXT
from tests.test_managed_local import prepared as prepared

POWER = "/heatSources/compressor/powerElecActual"
MODULATION = "/heatSources/actualModulation"
SUPPLY = "/heatSources/actualSupplyTemperature"
RETURN = "/heatSources/returnTemperature"
SETTING = "/heatingCircuits/hc1/maxFlowTemp"


def request(path):
    return request_for_path(path)


def signal(name="SRC.OutdoorTemp"):
    return make_request(
        "/signals/{signalId}", parameters={"signalId": name}, signal_ids=(name,)
    )


def inventory(fast=(), *, interval=60, cap=None, floor=None, now=0.0):
    chosen = frozenset(fast)
    result = ResourceInventory(CONTEXT.identity, interval, cap, floor, lambda: chosen)
    return result


def confirm(inv, path, now=0.0):
    item = request(path) if isinstance(path, str) else path
    inv.add(item, now)
    inv.accept(success(item, now, context=CONTEXT.identity), now)
    return inv.records[item.target]


# ---------------------------------------------------------------- policy


def test_only_live_data_points_may_be_read_fast():
    assert FAST_PERIOD == 10 and FAST_LIMIT == LOCAL_FAST_LIMIT == 10
    assert PERIODS[PollClass.LIVE] == 60
    for path in (POWER, MODULATION, SUPPLY, "/heatSources/hs1/refrigerant/status"):
        assert fast_eligible(request(path)), path
    assert not fast_eligible(request(SETTING))
    assert not fast_eligible(request_for_path("/signals"))
    assert not fast_eligible(signal())
    assert not fast_eligible(history())
    # No query either, should a live path ever take one.
    with_query = ReadRequest(request(POWER).definition, POWER, (("refresh", True),))
    assert not fast_eligible(with_query)
    # A radio device sends its values rarely, also a live one.
    devices = request_for_path("/devices/device1/roomtemperature")
    assert CLASSES[devices.definition.template] == PollClass.LIVE.value
    assert not fast_eligible(devices)
    assert path_eligible(POWER) and not path_eligible("/signals/SRC.OutdoorTemp")
    assert not path_eligible("/no/such/path") and not path_eligible(SETTING)


# ------------------------------------------------------------ the option


@pytest.mark.parametrize(
    "value",
    [
        {"enabled": True, "paths": []},
        {"enabled": False, "paths": [POWER]},
        {"enabled": True, "paths": [f"/x/{n}" for n in range(10)]},
    ],
)
def test_a_valid_choice_is_kept(value):
    assert validate_local_fast(value) == (value["enabled"], tuple(value["paths"]))


@pytest.mark.parametrize(
    "value",
    [
        None,
        [],
        {"enabled": True},
        {"paths": []},
        {"enabled": 1, "paths": []},
        {"enabled": True, "paths": POWER},
        {"enabled": True, "paths": [f"/x/{n}" for n in range(11)]},
        {"enabled": True, "paths": [POWER, POWER]},
        {"enabled": True, "paths": [3]},
        {"enabled": True, "paths": ["heatSources/x"]},
        {"enabled": True, "paths": ["/"]},
        {"enabled": True, "paths": ["/signals"]},
        {"enabled": True, "paths": ["/signals/SRC.OutdoorTemp"]},
        {"enabled": True, "paths": ["/recordings/x?interval=1"]},
        {"enabled": True, "paths": ["/a b"]},
        {"enabled": True, "paths": ["/" + "a" * 256]},
        {"enabled": True, "paths": [], "interval": 10},
    ],
)
def test_an_invalid_choice_is_refused(value):
    with pytest.raises(ConfigurationError, match="invalid_local_fast"):
        validate_local_fast(value)


ELEVEN = [f"/x/{n}" for n in range(11)]


@pytest.mark.parametrize(
    ("value", "enabled", "paths", "ignored"),
    [
        (None, False, (), ("not_an_object",)),
        ([], False, (), ("not_an_object",)),
        ({"enabled": True}, True, (), ("invalid_paths",)),
        ({"paths": [POWER]}, False, (POWER,), ("invalid_enabled",)),
        ({"enabled": 1, "paths": [POWER]}, False, (POWER,), ("invalid_enabled",)),
        ({"enabled": True, "paths": POWER}, True, (), ("invalid_paths",)),
        (
            {"enabled": True, "paths": ELEVEN},
            True,
            tuple(ELEVEN[:10]),
            ("too_many_paths",),
        ),
        (
            # RV095B2 K4: a path stored twice is used once, named apart.
            {"enabled": True, "paths": [POWER, POWER]},
            True,
            (POWER,),
            ("duplicate_paths",),
        ),
        (
            {"enabled": True, "paths": [POWER, 3, MODULATION, POWER]},
            True,
            (POWER, MODULATION),
            ("invalid_path", "duplicate_paths"),
        ),
        (
            {"enabled": True, "paths": [3, "/signals/SRC.OutdoorTemp", POWER]},
            True,
            (POWER,),
            ("invalid_path",),
        ),
        (
            {"enabled": True, "paths": [POWER], "interval": 10},
            True,
            (POWER,),
            ("unknown_keys",),
        ),
        ({"enabled": True, "paths": [POWER]}, True, (POWER,), ()),
    ],
)
def test_a_stored_choice_is_read_as_far_as_it_can_be(value, enabled, paths, ignored):
    """RV095B2 F4: what this version cannot use is ignored, never the whole
    entry refused; at most ten paths are used."""
    assert read_local_fast(value) == (enabled, paths, ignored)
    stored = {"local_fast": value} if value is not None else {}
    expected = (enabled, paths) if value is not None else (False, ())
    assert local_fast_choice(stored) == expected


def test_without_a_saved_choice_fast_reads_are_off():
    assert local_fast_choice({}) == (False, ())
    assert local_fast_choice({"local_interval": 60}) == (False, ())


# ---------------------------------------------------------- the inventory


def test_a_chosen_confirmed_live_value_is_read_every_10_seconds():
    inv = inventory({POWER, SETTING})
    record = confirm(inv, POWER)
    assert inv.base_period(record.request) == 60
    assert inv.period(record.request) == FAST_PERIOD
    assert inv.is_fast(record.request)
    # The next read is due 10 s after the previous one started.
    inv.accept(success(record.request, 100.0), 100.0)
    assert record.due == 110.0 and record.scheduled_period == 10
    # A setting is never fast, even when chosen.
    setting = confirm(inv, SETTING)
    assert inv.period(setting.request) == PERIODS[PollClass.SETTINGS]
    # Not chosen: the usual pace.
    other = confirm(inv, SUPPLY)
    assert inv.period(other.request) == 60 and not inv.is_fast(other.request)


def test_signals_are_never_read_fast():
    item = signal()
    inv = inventory({item.path, "/signals"})
    inv.signal_ids = frozenset({"SRC.OutdoorTemp"})
    record = confirm(inv, item)
    assert inv.period(record.request) == 60 and not inv.is_fast(record.request)


def test_a_missing_or_withdrawn_value_keeps_its_own_rules():
    inv = inventory({POWER, MODULATION, SUPPLY})
    unconfirmed = request(POWER)
    inv.add(unconfirmed, 0.0)
    assert inv.period(unconfirmed) == 60  # never confirmed: no fast reads
    record = confirm(inv, MODULATION)
    record.invalid = True
    assert inv.period(record.request) == 60
    record.invalid, record.active = False, False
    assert inv.period(record.request) == 60
    record.active = True
    assert inv.period(record.request) == FAST_PERIOD


def test_the_configured_interval_the_cloud_cap_and_the_hourly_rule_do_not_apply():
    inv = inventory(
        {POWER}, interval=900, cap=lambda request: 120, floor=lambda request: 3600
    )
    record = confirm(inv, POWER)
    assert inv.base_period(record.request) == 3600
    assert inv.period(record.request) == FAST_PERIOD


def test_freshness_keeps_the_usual_interval():
    inv = inventory({POWER})
    record = confirm(inv, POWER)
    inv.accept(success(record.request, 100.0), 100.0)
    assert inv.freshness_period(record) == 60
    view = inv.view(record, 130.0, source_ready=True)
    assert view.freshness is Freshness.FRESH and view.target_interval_seconds == 60
    # Late only after the usual interval and its grace, expired after three.
    assert inv.view(record, 169.9, source_ready=True).freshness is Freshness.FRESH
    assert inv.view(record, 170.0, source_ready=True).freshness is Freshness.LATE
    assert inv.view(record, 280.0, source_ready=True).freshness is Freshness.EXPIRED
    assert inv.next_expiry(100.0) == pytest.approx(170.0)


def test_choosing_a_value_pulls_its_next_read_forward_and_suspending_does_not():
    chosen: set[str] = set()
    inv = ResourceInventory(CONTEXT.identity, 60, fast=lambda: frozenset(chosen))
    record = confirm(inv, POWER)
    inv.accept(success(record.request, 100.0), 100.0)
    assert record.due == 160.0
    chosen.add(POWER)
    assert inv.periods_changed(105.0) and record.due == 110.0
    inv.accept(success(record.request, 110.0), 110.0)
    assert record.due == 120.0
    # Suspended: the read already planned stays, the next one is usual again.
    inv.fast_suspended = True
    assert not inv.periods_changed(112.0) and record.due == 120.0
    inv.accept(success(record.request, 120.0), 120.0)
    assert record.due == 180.0 and inv.freshness_period(record) == 60
    inv.fast_suspended = False
    assert inv.periods_changed(125.0) and record.due == 130.0


def test_fast_due_times_are_not_saved():
    from custom_components.bosch_buderus_heating.local_polling.planner import (
        PollPlanner,
    )

    chosen: set[str] = set()
    inv = ResourceInventory(CONTEXT.identity, 60, fast=lambda: frozenset(chosen))
    planner = PollPlanner(inv, 0.0)
    record = confirm(inv, POWER)
    inv.accept(success(record.request, 100.0), 100.0)
    before = schedule_state(planner)
    chosen.add(POWER)
    inv.periods_changed(101.0)
    inv.accept(success(record.request, 110.0), 110.0)
    assert record.due == 120.0
    assert schedule_state(planner) == before


# ---------------------------------------------------------------- the load


def test_the_extra_reads_are_the_fast_ones_less_the_usual_ones():
    inv = inventory({POWER, MODULATION, SETTING})
    for path in (POWER, MODULATION, SUPPLY, SETTING):
        confirm(inv, path)
    unconfirmed = request(RETURN)
    inv.add(unconfirmed, 0.0)
    chosen = frozenset({POWER, MODULATION, SETTING, RETURN})
    # 2 x (6 - 1): a setting and a path without a value add nothing.
    assert fast_extra(inv, chosen) == pytest.approx(10.0)
    slow = inventory({POWER}, interval=300)
    confirm(slow, POWER)
    assert fast_extra(slow, frozenset({POWER})) == pytest.approx(6 - 0.2)
    # The plan counts fast reads; its base does not.
    data = ReadTrack.DATA_POINTS
    assert needed_starts(inv, data) == pytest.approx(6 + 6 + 1 + 0.2)
    assert needed_starts(inv, data, base=True) == pytest.approx(1 + 1 + 1 + 0.2)


def test_the_estimate_uses_the_spacing_without_the_brake_or_the_read_time():
    inv = inventory()
    for path in (POWER, MODULATION):
        confirm(inv, path)
    estimate = fast_estimate(inv, frozenset({POWER, MODULATION}), 0.3, None)
    # (2 + 10) reads a minute x 0.3 s over 57 s.
    assert estimate.base_percent == round(2 * 0.3 / 57 * 100)
    assert estimate.percent == round(12 * 0.3 / 57 * 100)
    assert estimate.extra_per_minute == pytest.approx(10.0) and estimate.counted == 2
    # A longer end-to-end time counts instead of the spacing.
    longer = fast_estimate(inv, frozenset({POWER}), 0.1, 0.5)
    assert longer.percent == round(7 * 0.5 / 57 * 100)


@pytest.mark.parametrize(
    ("percent", "verdict"),
    [
        (0, "ok"),
        (79, "ok"),
        (80, "warn"),
        (99, "warn"),
        (100, "warn"),
        (101, "overload"),
    ],
)
def test_80_percent_asks_and_above_100_percent_refuses(percent, verdict):
    assert (FAST_WARN_PERCENT, FAST_LIMIT_PERCENT) == (80, 100)
    assert fast_verdict(percent) == verdict


# --------------------------------------------------------------- the choice


def test_the_proposal_follows_the_agreed_order():
    paths = [
        "/heatSources/hs2/refrigerant/compressorActualSpeed",
        "/heatSources/hs1/refrigerant/compressorActualSpeed",
        "/heatSources/hs1/refrigerant/compressorElecPowerActual",
        POWER,
        MODULATION,
        "/heatSources/hs1/refrigerant/status",
        "/heatSources/Source/eHeater/status",
        "/heatSources/additionalHeater/primary/status",
        "/heatSources/eHeater/powerElecActual",
        SUPPLY,
        RETURN,
        "/heatSources/additionalHeater/flowTemp",
        "/heatSources/hs1/supplyFlowCondenserTemp",
        "/heatSources/flameStatus",
    ]
    assert propose(paths) == [
        POWER,
        MODULATION,
        "/heatSources/hs1/refrigerant/compressorActualSpeed",
        "/heatSources/hs2/refrigerant/compressorActualSpeed",
        "/heatSources/hs1/refrigerant/status",
        "/heatSources/Source/eHeater/status",
        "/heatSources/eHeater/powerElecActual",
        SUPPLY,
        RETURN,
        "/heatSources/additionalHeater/flowTemp",
    ]
    assert len(propose(paths)) == FAST_LIMIT


def test_the_proposal_takes_the_second_form_only_without_the_first():
    assert propose(
        [
            "/heatSources/hs1/refrigerant/compressorElecPowerActual",
            "/heatSources/additionalHeater/primary/status",
            "/heatSources/eHeater/powerElecActualLowResolution",
        ]
    ) == [
        "/heatSources/hs1/refrigerant/compressorElecPowerActual",
        "/heatSources/additionalHeater/primary/status",
        "/heatSources/eHeater/powerElecActualLowResolution",
    ]


def test_a_boiler_gets_its_own_proposal():
    assert propose(
        [RETURN, SUPPLY, "/heatSources/flameStatus", MODULATION, SETTING]
    ) == [MODULATION, "/heatSources/flameStatus", SUPPLY, RETURN]
    assert propose([]) == []


def test_a_path_needs_an_enabled_entity_that_shows_its_local_value():
    local = PathUse(True, True, (("sensor", "a", True),))
    cloud = PathUse(True, False, (("sensor", "b", False),))
    off = PathUse(False, False, (("sensor", "c", True),))
    assert path_reason(POWER, local, False) is None
    assert path_reason(POWER, cloud, True) is None  # paired, local values on
    assert path_reason(POWER, cloud, False) == NOT_SHOWN
    # Not paired: a cloud entity shows its cloud value.
    unpaired = "/heatSources/hs1/refrigerant/compressorElecPowerActual"
    assert path_reason(unpaired, cloud, True) == NOT_SHOWN
    assert path_reason(POWER, off, True) == DISABLED
    assert path_reason(POWER, None, True) == NO_ENTITY
    # A counter shows its cloud value until the counts allow a change.
    counter = "/heatSources/emon/chConsumption"
    assert pair_for_path(counter).counter
    assert not shows_local(counter, cloud, True)
    assert shows_local(counter, local, False)
    assert path_reason("/signals/SRC.OutdoorTemp", local, True) == NOT_ELIGIBLE
    assert path_reason(SETTING, local, True) == NOT_ELIGIBLE


def test_local_entities_show_their_local_value():
    assert shows_local_reading(SimpleNamespace(shows_local_reading=True))
    view = SimpleNamespace(coordinator=SimpleNamespace(read_only_view=True))
    assert shows_local_reading(view)
    cloud = SimpleNamespace(coordinator=SimpleNamespace(read_only_view=False))
    assert not shows_local_reading(cloud)
    from custom_components.bosch_buderus_heating.local_only_sensor import (
        BoschBuderusLocalOnlySensor,
    )

    assert BoschBuderusLocalOnlySensor.shows_local_reading is True


# ------------------------------------------------------------- the service


class _Client:
    """Answers at once; ``result`` replaces the answer of the next reads."""

    def __init__(self, clock):
        self.clock, self.calls, self.result = clock, [], None

    async def read(self, request, **_options):
        self.calls.append((self.clock(), request))
        if self.result is not None:
            return self.result(request)
        return success(request, self.clock())

    async def close(self):
        return None


@pytest.fixture
async def fast_service(hass, tmp_path, monkeypatch):
    from custom_components.bosch_buderus_heating.local_polling.storage import (
        LocalScheduleStore,
    )
    from tests.test_local_polling import no_discovery

    monkeypatch.setattr(service_module, "start_offset", lambda scope: 0)
    built = []

    def build(clock, chosen):
        budget = LocalReadBudget(CONTEXT, clock=clock)
        client = _Client(clock)
        store = LocalScheduleStore(hass, "synthetic-scope")
        store._path = tmp_path / "schedule.json"
        result = service_module.LocalPollingService(
            CONTEXT,
            client,
            budget,
            store,
            is_current=lambda: True,
            publish=lambda snapshot: None,
            clock=clock,
            fast=lambda: frozenset(chosen),
        )
        result._loaded = True
        result._next_save_check = float("inf")
        no_discovery(result.planner)
        result.confirm_identity(CONTEXT.identity)
        built.append(result)
        return result, client

    yield build
    for result in built:
        await result.close()


def _with_values(polling, clock, *paths):
    for path in paths:
        polling.inventory.add(request(path), clock() - 100)
        polling.inventory.accept(success(request(path), clock() - 100), clock() - 100)
    return [polling.inventory.records[request(path).target] for path in paths]


async def test_without_a_choice_nothing_is_suspended(fast_service):
    clock = Clock()
    polling, _ = fast_service(clock, set())
    _with_values(polling, clock, POWER)
    polling.budget.brake("timeout")
    polling._update_fast(clock())
    assert polling.fast_reason is None and not polling.inventory.fast_suspended
    assert polling.fast_state()["chosen"] == 0


async def test_the_brake_puts_fast_values_back_to_the_usual_interval(fast_service):
    clock = Clock()
    polling, _ = fast_service(clock, {POWER})
    (record,) = _with_values(polling, clock, POWER)
    polling._update_fast(clock())
    assert polling.fast_reason is None and polling.inventory.is_fast(record.request)
    polling.budget.brake("timeout")
    polling._update_fast(clock())
    assert polling.fast_reason == "brake"
    assert polling.inventory.period(record.request) == 60
    state = polling.fast_state()
    assert state["suspended"] and state["suspend_reason"] == "brake"
    assert state["active"] == [POWER] and state["extra_reads_per_minute"] == 0.0
    clock.advance(300)
    polling._update_fast(clock())
    assert polling.fast_reason is None
    assert polling.inventory.period(record.request) == FAST_PERIOD
    assert polling.fast_state()["extra_reads_per_minute"] == 5.0


async def test_a_pause_and_the_minute_after_it_keep_the_usual_interval(fast_service):
    clock = Clock()
    polling, _ = fast_service(clock, {POWER})
    (record,) = _with_values(polling, clock, POWER)
    polling.inventory.accept(success(record.request, clock()), clock())
    assert record.due == clock() + 10
    polling.budget.defer(120)
    polling._update_fast(clock())
    assert polling.fast_reason == "pause"
    polling.inventory.accept(success(record.request, clock()), clock())
    assert record.due == clock() + 60
    clock.advance(121)
    polling._update_fast(clock())
    assert polling.fast_reason == "hold"
    clock.advance(58.9)
    polling._update_fast(clock())
    assert polling.fast_reason == "hold"
    clock.advance(0.2)
    polling._update_fast(clock())
    assert polling.fast_reason is None
    # Resumed: the value is due (already since its usual interval passed).
    assert record.due <= clock()
    assert polling.inventory.period(record.request) == FAST_PERIOD


@pytest.mark.parametrize(
    ("state", "status", "holds"),
    [
        (ReadState.DEFERRED, None, True),
        (ReadState.ACCESS_ERROR, 429, True),
        (ReadState.ACCESS_ERROR, 503, True),
        (ReadState.PATH_ERROR, 500, True),
        (ReadState.PATH_ERROR, 404, False),
        (ReadState.SUCCESS, 200, False),
    ],
)
async def test_a_refused_read_holds_fast_reads_for_a_minute(
    fast_service, state, status, holds
):
    clock = Clock()
    polling, _ = fast_service(clock, {POWER})
    _with_values(polling, clock, POWER)
    polling._fast_refused(ReadResult(request(POWER), state, status))
    polling._update_fast(clock())
    assert (polling.fast_reason == "hold") is holds
    clock.advance(59.9)
    polling._update_fast(clock())
    assert (polling.fast_reason == "hold") is holds
    clock.advance(0.2)
    polling._update_fast(clock())
    assert polling.fast_reason is None


async def test_a_deferred_scheduled_read_holds_fast_reads(fast_service):
    clock = Clock()
    polling, client = fast_service(clock, {POWER})
    (record,) = _with_values(polling, clock, POWER)
    record.due = clock()
    client.result = lambda item: ReadResult(item, ReadState.DEFERRED, problem="busy")
    await polling._step()
    for task in tuple(polling._workers.values()):
        await task
    assert client.calls
    polling._update_fast(clock())
    assert polling.fast_reason == "hold"


async def test_an_overloaded_data_point_track_puts_fast_values_back(fast_service):
    clock = Clock()
    polling, _ = fast_service(clock, {POWER, MODULATION})
    records = _with_values(polling, clock, POWER, MODULATION)
    for _ in range(32):
        polling.budget.observe_read(5.0, track=ReadTrack.DATA_POINTS)
    # (2 + 10) reads a minute x 5 s over 57 s: 105 %.
    assert polling.fast_estimate(frozenset({POWER, MODULATION})).percent == 105
    _fall_back_for_load(polling, clock)
    assert all(polling.inventory.period(r.request) == 60 for r in records)
    for _ in range(32):
        polling.budget.observe_read(0.3, track=ReadTrack.DATA_POINTS)
    # Back to fast only after FAST_LOAD_HOLD seconds, looked at every
    # FAST_LOAD_CHECK seconds.
    clock.advance(service_module.FAST_LOAD_HOLD - 0.1)
    polling._update_fast(clock())
    assert polling.fast_reason == "load"
    clock.advance(service_module.FAST_LOAD_CHECK)
    polling._update_fast(clock())
    assert polling.fast_reason is None
    assert all(polling.inventory.period(r.request) == FAST_PERIOD for r in records)


def _observe(polling, seconds):
    for _ in range(32):
        polling.budget.observe_read(seconds, track=ReadTrack.DATA_POINTS)


def _fall_back_for_load(polling, clock):
    """RV095B2 K1: the fast values fall back for the load only after
    FAST_OVERLOAD_CHECKS checks in a row above 100 %, FAST_LOAD_CHECK
    seconds apart; the last of them starts FAST_LOAD_HOLD."""
    checks = service_module.FAST_OVERLOAD_CHECKS
    assert checks == 3
    for check in range(checks):
        if check:
            clock.advance(service_module.FAST_LOAD_CHECK)
        polling._update_fast(clock())
        assert polling.fast_reason == ("load" if check == checks - 1 else None)


async def test_a_single_peak_of_the_load_keeps_the_fast_values(fast_service):
    """RV095B2 K1: the estimate swings by 10-20 points on a slow host; a
    check above 100 % between checks below it does not stop the fast
    values, only three in a row do."""
    clock = Clock()
    polling, _ = fast_service(clock, {POWER, MODULATION})
    _with_values(polling, clock, POWER, MODULATION)
    for _ in range(20):
        for seconds in (4.9, 4.9, 4.5):  # 103 %, 103 %, 95 %
            _observe(polling, seconds)
            polling._update_fast(clock())
            assert polling.fast_reason is None
            clock.advance(service_module.FAST_LOAD_CHECK)
    _observe(polling, 4.9)
    _fall_back_for_load(polling, clock)


async def test_another_choice_is_not_held_back_by_the_load_of_the_last(
    fast_service,
):
    """RV095B2 K1: fallen back for the load, a new choice is checked against
    100 % at once, not against the 90 % and the minimum time of the old
    fall back."""
    clock = Clock()
    polling, _ = fast_service(clock, {POWER, MODULATION})
    _with_values(polling, clock, POWER, MODULATION)
    _observe(polling, 4.9)  # 103 %
    _fall_back_for_load(polling, clock)
    _observe(polling, 4.5)  # 95 %: above 90 %, within FAST_LOAD_HOLD
    clock.advance(service_module.FAST_LOAD_CHECK)
    polling._update_fast(clock())
    assert polling.fast_reason == "load"
    polling.periods_changed()
    polling._update_fast(clock())
    assert polling.fast_reason is None


async def test_the_load_gate_returns_only_below_90_percent(fast_service):
    """RV095B2 F1: fallen back above 100 %, the fast values return only
    below 90 %, never within FAST_LOAD_HOLD seconds."""
    clock = Clock()
    polling, _ = fast_service(clock, {POWER, MODULATION})
    _with_values(polling, clock, POWER, MODULATION)
    _observe(polling, 4.9)  # (2 + 10) reads a minute: 103 %
    assert polling.fast_estimate(frozenset({POWER, MODULATION})).percent == 103
    _fall_back_for_load(polling, clock)
    _observe(polling, 4.7)  # 99 %: no longer above 100 %, not below 90 %
    for _ in range(60):
        clock.advance(service_module.FAST_LOAD_CHECK)
        polling._update_fast(clock())
        assert polling.fast_reason == "load"
    _observe(polling, 4.2)  # 88 %
    clock.advance(service_module.FAST_LOAD_CHECK)
    polling._update_fast(clock())
    assert polling.fast_reason is None
    assert service_module.FAST_RESUME_PERCENT == 90
    assert service_module.FAST_LOAD_HOLD == 300.0


async def test_the_load_gate_holds_its_minimum_time(fast_service):
    clock = Clock()
    polling, _ = fast_service(clock, {POWER, MODULATION})
    _with_values(polling, clock, POWER, MODULATION)
    _observe(polling, 4.9)
    _fall_back_for_load(polling, clock)
    _observe(polling, 0.3)  # far below 90 % at once
    for _ in range(29):
        clock.advance(service_module.FAST_LOAD_CHECK)
        polling._update_fast(clock())
        assert polling.fast_reason == "load"
    clock.advance(service_module.FAST_LOAD_CHECK)
    polling._update_fast(clock())
    assert polling.fast_reason is None


async def _reads_in_ten_minutes(fast_service, read_time):
    """Reads of one chosen value in 10 minutes with the real scheduler, the
    read time depending on whether the fast reads run (RV095B2 X7)."""
    clock = Clock()
    polling, client = fast_service(clock, {POWER, MODULATION})
    for record in _with_values(polling, clock, POWER, MODULATION):
        record.due = clock()
    changes, last = 0, "start"
    for _ in range(600):
        fast = not polling.inventory.fast_suspended
        for _ in range(4):
            polling.budget.observe_read(read_time(fast), track=ReadTrack.DATA_POINTS)
        await polling._step()
        for task in tuple(polling._workers.values()):
            await task
        if polling.fast_reason != last:
            changes, last = changes + 1, polling.fast_reason
        clock.advance(1)
    return sum(1 for _, item in client.calls if item.path == POWER), changes


async def test_a_load_close_to_the_limit_really_slows_the_fast_values(fast_service):
    """RV095B2 F1: with read times 4 % longer while the fast reads run, the
    estimate swings around 100 %. Without hysteresis the gate switched every
    10 s and the value was still read 60 times in 10 minutes. RV095B2 K1:
    a load always above 100 % falls back after three checks (20 s), one
    fast read more than at the first check."""
    fast = await _reads_in_ten_minutes(fast_service, lambda fast: 1.0)
    over = await _reads_in_ten_minutes(fast_service, lambda fast: 5.0)
    near = await _reads_in_ten_minutes(fast_service, lambda fast: 4.9 if fast else 4.7)
    assert fast == (60, 1)
    assert over == (11, 2)
    assert near[0] <= 15 and near[1] <= 3


async def test_falling_back_moves_the_next_fast_read_to_the_usual_interval(
    fast_service,
):
    """RV095B2 F1: the read planned 10 s after the last one moves to the usual
    interval; back to fast, the values start again spread over 10 s."""
    clock = Clock()
    polling, _ = fast_service(clock, {POWER, MODULATION})
    records = _with_values(polling, clock, POWER, MODULATION)
    start = clock()
    for record in records:
        polling.inventory.accept(success(record.request, start), start)
        assert record.due == start + FAST_PERIOD
    clock.advance(2)
    polling.budget.brake("timeout")
    polling._update_fast(clock())
    assert polling.fast_reason == "brake"
    assert [record.due for record in records] == [start + 60] * 2

    # Back after a hold: spread over 10 s, not both due at the same moment.
    clock = Clock()
    polling, _ = fast_service(clock, {POWER, MODULATION})
    records = _with_values(polling, clock, POWER, MODULATION)
    start = clock()
    polling._fast_refused(ReadResult(request(POWER), ReadState.DEFERRED))
    polling._update_fast(clock())
    assert polling.fast_reason == "hold"
    clock.advance(55)
    for record in records:
        polling.inventory.accept(success(record.request, clock()), clock())
    assert [record.due for record in records] == [start + 115] * 2
    clock.advance(5.1)
    polling._update_fast(clock())
    assert polling.fast_reason is None
    dues = sorted(record.due for record in records)
    assert dues == [pytest.approx(start + 65.1), pytest.approx(start + 70.1)]

    inv = inventory({POWER, MODULATION})
    power, modulation = confirm(inv, POWER), confirm(inv, MODULATION)
    inv.accept(success(power.request, 100.0), 100.0)
    inv.accept(success(modulation.request, 101.0), 101.0)
    assert (power.due, modulation.due) == (110.0, 111.0)
    inv.suspend_fast()
    assert (power.due, modulation.due) == (160.0, 161.0)
    assert inv.period(power.request) == 60
    inv.accept(success(power.request, 160.0), 160.0)
    inv.accept(success(modulation.request, 161.0), 161.0)
    assert (power.due, modulation.due) == (220.0, 221.0)
    inv.resume_fast(170.0)
    # Spread over the next 10 s, not both due at once.
    assert (power.due, modulation.due) == (175.0, 180.0)
    # One due by now keeps its time.
    inv.suspend_fast()
    power.due = 150.0
    inv.resume_fast(200.0)
    assert power.due == 150.0


async def test_exactly_100_percent_still_reads_fast(fast_service):
    clock = Clock()
    polling, _ = fast_service(clock, {POWER})
    _with_values(polling, clock, POWER)
    # (1 + 5) reads a minute: 9.5 s a read is exactly 100 %.
    for _ in range(32):
        polling.budget.observe_read(9.5, track=ReadTrack.DATA_POINTS)
    assert polling.fast_estimate(frozenset({POWER})).percent == 100
    polling._update_fast(clock())
    assert polling.fast_reason is None
    for _ in range(32):
        polling.budget.observe_read(9.6, track=ReadTrack.DATA_POINTS)
    assert polling.fast_estimate(frozenset({POWER})).percent == 101
    polling.periods_changed()  # another choice: checked anew at once
    _fall_back_for_load(polling, clock)


async def test_the_scheduler_reads_a_fast_value_every_10_seconds(fast_service):
    clock = Clock()
    polling, client = fast_service(clock, {POWER})
    (record,) = _with_values(polling, clock, POWER)
    record.due = clock()
    starts = []
    for _ in range(7):
        await polling._step()
        for task in tuple(polling._workers.values()):
            await task
        starts.extend(at for at, item in client.calls if at not in starts)
        clock.advance(10)
    assert [round(b - a, 3) for a, b in itertools.pairwise(starts)] == [10.0] * (
        len(starts) - 1
    )
    assert len(starts) == 7


# ------------------------------------------------ configuration and restart


def _topology():
    from tests.test_configuration_changes import topology

    return topology()


@pytest.mark.parametrize(
    ("change", "restarts"),
    [
        ("fast", False),
        ("fast_off", False),
        ("interval", True),
        ("both", True),
    ],
)
def test_a_new_fast_choice_never_restarts_the_access(change, restarts):
    """Only "local_fast" is taken while the access runs; its interval and
    every other option of an access still restart it."""
    from custom_components.bosch_buderus_heating.configuration import (
        load_configuration,
    )
    from custom_components.bosch_buderus_heating.configuration_changes import (
        ConfigurationRuns,
    )
    from tests.test_configuration import OWNER

    before, _cloud, _target, _binding, _others = _topology()
    runs = ConfigurationRuns(before)
    local = runs.capture("local", "local")
    data, options = before.to_data(), before.to_options()
    settings = options["connections"]["local"]
    if change in ("fast", "both"):
        settings["local_fast"] = {"enabled": True, "paths": [POWER]}
    if change == "fast_off":
        settings["local_fast"] = {"enabled": False, "paths": [POWER, MODULATION]}
    if change in ("interval", "both"):
        settings["local_interval"] = 300
    after = load_configuration(OWNER, data, options)
    changes = configuration_changes(before, after)
    assert ("local" in changes.connections) is restarts
    runs.update(after)
    assert runs.accepts(local) is not restarts
    assert after.to_options()["connections"]["local"] == settings


def test_an_entry_without_the_option_loads_unchanged():
    """No migration: a stored entry without "local_fast" loads as before and
    keeps no such key; a stored choice this version cannot read in full
    still loads."""
    from custom_components.bosch_buderus_heating.configuration import (
        STORAGE_MINOR_VERSION,
        load_configuration,
    )
    from tests.test_configuration import OWNER

    before, *_ = _topology()
    assert STORAGE_MINOR_VERSION == 1
    data, options = before.to_data(), before.to_options()
    assert "local_fast" not in options["connections"]["local"]
    again = load_configuration(OWNER, data, options)
    assert again.to_options() == options
    # RV095B2 F4: a stored choice this version cannot read in full (a later
    # version, edited by hand) loads; it is kept as stored and read as far as
    # it can be.
    for value in (
        {"enabled": "yes", "paths": []},
        {"enabled": True, "paths": [f"/x/{n}" for n in range(12)]},
        {"enabled": True, "paths": [MODULATION], "interval": 5},
        "on",
    ):
        options["connections"]["local"]["local_fast"] = value
        loaded = load_configuration(OWNER, data, options)
        assert loaded.to_options()["connections"]["local"]["local_fast"] == value


async def test_the_choice_is_saved_for_a_k40_access_only(hass):
    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )
    from tests.test_connection_runtime import entry_for

    entry, cloud, _target = entry_for(hass)
    management = ConfigurationManagement(hass, entry)
    with pytest.raises(ConfigurationError, match="unsupported_connection"):
        management.set_local_fast(management.edit(cloud), True, [POWER])
    before = management.current()
    with pytest.raises(ConfigurationError, match="invalid_local_fast"):
        management.set_local_fast(
            management.edit("local"), True, [f"/x/{n}" for n in range(11)]
        )
    assert management.current() == before
    management.set_local_fast(management.edit("local"), True, [POWER, MODULATION])
    settings = management.current().to_options()["connections"]["local"]
    assert settings["local_fast"] == {"enabled": True, "paths": [POWER, MODULATION]}
    # RV095B2 K4: a path given twice is saved once.
    management.set_local_fast(
        management.edit("local"), True, [POWER, MODULATION, POWER]
    )
    settings = management.current().to_options()["connections"]["local"]
    assert settings["local_fast"] == {"enabled": True, "paths": [POWER, MODULATION]}
    # Switched off, the paths stay for later.
    management.set_local_fast(management.edit("local"), False, [POWER, MODULATION])
    settings = management.current().to_options()["connections"]["local"]
    assert settings["local_fast"] == {"enabled": False, "paths": [POWER, MODULATION]}
    assert settings.get("local_interval", 60) == 60


async def test_an_icom_access_has_no_fast_reads(hass, monkeypatch):
    from custom_components.bosch_buderus_heating import configuration_management
    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )
    from tests.test_connection_runtime import entry_for

    entry, _cloud, _target = entry_for(hass)
    management = ConfigurationManagement(hass, entry)
    monkeypatch.setattr(
        configuration_management, "is_icom_connection", lambda data: True
    )
    with pytest.raises(ConfigurationError, match="unsupported_connection"):
        management.set_local_fast(management.edit("local"), True, [POWER])


# ------------------------------------------------------------ entity use


async def test_entity_use_knows_the_entities_of_a_single_path(hass):
    from custom_components.bosch_buderus_heating.const import DOMAIN
    from custom_components.bosch_buderus_heating.entity_use import entity_use
    from tests.ha_test_helpers import MockConfigEntry
    from tests.test_entity_use import entity, register

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    use = entity_use(hass, entry)
    calls = []
    use.add_listener(lambda: calls.append(use.revision))
    local = entity("000123:power", POWER, shows_local_reading=True)
    cloud = entity("000123:modulation", MODULATION)
    combined = entity("000123:cop", SUPPLY, extra_resource_paths=(RETURN,))
    disabled = entity("000123:return", RETURN, shows_local_reading=True)
    for item in (local, cloud, combined, disabled):
        use.note("sensor", item)
    register(hass, entry, "sensor", "000123:power", disabled=False)
    register(hass, entry, "sensor", "000123:modulation", disabled=False)
    register(hass, entry, "sensor", "000123:return")
    use.refresh()
    single = use.single_paths("000123")
    assert set(single) == {POWER, MODULATION, RETURN}
    assert single[POWER] == PathUse(True, True, (("sensor", "000123:power", True),))
    assert single[MODULATION].enabled and not single[MODULATION].enabled_local
    assert not single[RETURN].enabled and not single[RETURN].enabled_local
    assert calls == [use.revision] and use.revision >= 1
    # Unchanged: the same answer, no listener call.
    use.refresh()
    assert use.single_paths("000123") is single and len(calls) == 1
    assert use.single_paths("other") == {}


async def test_a_removed_entity_no_longer_shows_its_path(hass):
    """RV095B2 F2: an entity removed from the registry while the entry runs
    (for example a local-only sensor handed over to the cloud entity) no
    longer counts as an enabled local entity of its path."""
    from homeassistant.helpers import entity_registry as er

    from custom_components.bosch_buderus_heating.const import DOMAIN
    from custom_components.bosch_buderus_heating.entity_use import entity_use
    from tests.ha_test_helpers import MockConfigEntry
    from tests.test_entity_use import entity, register

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    use = entity_use(hass, entry)
    use.note("sensor", entity("000123:power", POWER, shows_local_reading=True))
    entity_id = register(hass, entry, "sensor", "000123:power", disabled=False)
    use.refresh()
    assert use.single_paths("000123")[POWER].enabled_local
    er.async_get(hass).async_remove(entity_id)
    use.refresh()
    assert POWER not in use.single_paths("000123")
    assert path_reason(POWER, use.single_paths("000123").get(POWER), True) == NO_ENTITY
    # Registered again: it counts again.
    register(hass, entry, "sensor", "000123:power", disabled=False)
    use.refresh()
    assert use.single_paths("000123")[POWER].enabled_local


# --------------------------------------------------- the running access


def _gave(service, now, path):
    """The gateway gave a value for ``path`` (read by the running plan)."""
    item = request(path)
    service.inventory.add(item, now)
    service.inventory.accept(success(item, now, context=service.inventory.context), now)
    assert service.inventory.records[item.target].confirmed


async def test_a_running_access_takes_a_new_choice_without_a_restart(hass, prepared):
    from homeassistant.helpers import entity_registry as er

    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )
    from custom_components.bosch_buderus_heating.entity_use import entity_use
    from tests.test_connection_runtime import settle
    from tests.test_entity_use import entity, register
    from tests.test_managed_local import ready, wait_until

    p = prepared
    await ready(hass, p)
    source = p.runtime.connection_driver("local").sources["local"]
    service = source.service
    probes = len(p.probes)
    use = entity_use(hass, p.entry)
    use.note("sensor", entity("000123:power", POWER, shows_local_reading=True))
    power = register(hass, p.entry, "sensor", "000123:power", disabled=False)
    use.refresh()
    _gave(service, p.clock(), POWER)
    assert source.diagnostics()["fast_reads"]["enabled"] is False
    assert source.fast_status() is None
    management = ConfigurationManagement(hass, p.entry)
    management.set_local_fast(management.edit("local"), True, [POWER, MODULATION])
    await settle(hass)
    # Taken by the running access: no new start check, no new service.
    assert p.runtime.connection_driver("local").sources["local"] is source
    assert source.service is service and len(p.probes) == probes
    assert service.inventory.is_fast(request(POWER))
    report = source.diagnostics()
    assert report["fast_reads"] == {
        "enabled": True,
        "paths": [MODULATION, POWER],
        "active": [POWER],
        "ignored": {MODULATION: "no_entity"},
        "suspended": False,
        "suspend_reason": None,
        "extra_reads_per_minute": 5.0,
        "stored_ignored": [],
    }
    row = next(item for item in report["resources"] if item["path"] == POWER)
    assert row["fast"] is True and row["read_interval_seconds"] == FAST_PERIOD
    assert row["target_interval_seconds"] == 60
    other = next(item for item in report["resources"] if item["path"] != POWER)
    assert other["fast"] is False and other["read_interval_seconds"] == 60
    assert source.fast_status() == (1, None)
    json.dumps(report)
    # The entity disabled: the value is read at its usual pace again.
    er.async_get(hass).async_update_entity(
        power, disabled_by=er.RegistryEntryDisabler.USER
    )
    use.refresh()
    await settle(hass)
    assert not service.inventory.is_fast(request(POWER))
    assert source.diagnostics()["fast_reads"]["ignored"][POWER] == "disabled"
    assert source.fast_status() == (0, None)
    # Switched off.
    management.set_local_fast(management.edit("local"), False, [POWER])
    await settle(hass)
    assert source.diagnostics()["fast_reads"]["enabled"] is False
    assert service.inventory.fast_paths() == frozenset()
    assert source.service is service and len(p.probes) == probes
    # RV095B2 F4: a stored value with a key this version does not know is
    # used as far as it can be; the diagnostics name what was ignored.
    current = management.current()
    options = current.to_options()
    options["connections"]["local"]["local_fast"] = {
        "enabled": True,
        "paths": [POWER],
        "interval": 5,
    }
    management._save(current.to_data(), options)
    await settle(hass)
    report = source.diagnostics()["fast_reads"]
    assert report["enabled"] is True and report["paths"] == [POWER]
    assert report["stored_ignored"] == ["unknown_keys"]
    assert source.service is service and len(p.probes) == probes
    # The interval of the access still restarts it.
    management.set_local_interval(management.edit("local"), 120)
    await wait_until(
        hass,
        lambda: (
            p.runtime.connection_driver("local") is not None
            and p.runtime.connection_driver("local").sources.get("local") is not None
            and p.runtime.connection_driver("local").sources["local"] is not source
            and p.runtime.connection_driver("local").sources["local"].service
            is not None
        ),
    )
    assert len(p.probes) == probes + 1


async def test_a_cloud_entity_is_read_fast_only_with_local_values(hass, prepared):
    """A cloud entity of a paired reading shows the local value only with
    "Use local values for existing entities" on; the option is a view
    preference, so the access keeps running."""
    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )
    from custom_components.bosch_buderus_heating.entity_use import entity_use
    from tests.test_connection_runtime import settle
    from tests.test_entity_use import entity, register
    from tests.test_managed_local import ready

    p = prepared
    await ready(hass, p)
    source = p.runtime.connection_driver("local").sources["local"]
    service = source.service
    use = entity_use(hass, p.entry)
    use.note("sensor", entity("000123:modulation", MODULATION))
    register(hass, p.entry, "sensor", "000123:modulation", disabled=False)
    use.refresh()
    _gave(service, p.clock(), MODULATION)
    management = ConfigurationManagement(hass, p.entry)
    management.set_local_values(management.edit("local"), False)
    management.set_local_fast(management.edit("local"), True, [MODULATION])
    await settle(hass)
    assert p.runtime.connection_driver("local").sources["local"] is source
    assert not service.inventory.is_fast(request(MODULATION))
    assert source.diagnostics()["fast_reads"]["ignored"] == {MODULATION: "not_shown"}
    management.set_local_values(management.edit("local"), True)
    await settle(hass)
    assert p.runtime.connection_driver("local").sources["local"] is source
    assert service.inventory.is_fast(request(MODULATION))
    assert source.diagnostics()["fast_reads"]["ignored"] == {}


# ------------------------------------------------------- reference plant


def test_reference_plant_with_ten_fast_values(monkeypatch):
    """Signals 360 ms and 57 a minute, data points 31 ms and 50 a minute,
    Home Assistant 250-350 ms end to end per read (as in package B), with
    and without ten fast values: the fast ones every 10 s (13 s at most, the
    reserve of a minute), the others and the signals as before."""
    import statistics

    from custom_components.bosch_buderus_heating.local_budget import TRACKS
    from tests.test_local_brake import Profile, simulate_plant

    profile = Profile(setup=0.06, gateway=0.031, after=0.17, signal_gateway=0.36)
    runs = {
        count: simulate_plant(
            monkeypatch, profile, live_data=50, live_signals=57, fast_count=count
        )
        for count in (0, 10)
    }
    figures = {}
    for count, result in runs.items():
        entry = {
            "reads_per_minute": round(result.reads / result.seconds * 60, 1),
            "data_points_load": result.load.data_points.percent,
            "signals_load": result.load.signals.percent,
            "data_points_needed": round(result.load.data_points.needed, 1),
        }
        for track in TRACKS:
            values = result.by_track[track]
            entry[track.value] = (
                round(statistics.median(values), 2),
                round(statistics.quantiles(values, n=20)[-1], 2),
            )
        if result.fast_intervals:
            values = result.fast_intervals
            entry["fast"] = (
                round(statistics.median(values), 2),
                round(statistics.quantiles(values, n=20)[-1], 2),
                round(max(values), 2),
            )
        figures[count] = entry
    print("FAST REFERENCE", figures)
    off, on = figures[0], figures[10]
    for track in TRACKS:
        median, p95 = on[track.value]
        assert median <= 60.5 and p95 <= 61.5, (track, on)
        # Not worse than without fast reads (a little scatter allowed).
        assert median <= off[track.value][0] + 0.1, (track, off, on)
        assert p95 <= off[track.value][1] + 0.25, (track, off, on)
    median, p95, maximum = on["fast"]
    assert median <= 10.2 and p95 <= 13.1 and maximum <= 13.5, on
    # 10 values: 6 instead of 1 read a minute each.
    assert 45 <= on["reads_per_minute"] - off["reads_per_minute"] <= 52, figures
    assert on["data_points_needed"] == pytest.approx(off["data_points_needed"] + 50)
    assert on["data_points_load"] < 80, figures
    assert runs[10].fast_state["suspended"] is False
    assert len(runs[10].fast_state["active"]) == 10
