"""LAT01: slower signal classes and the local read capacity sensor."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.const import PERCENTAGE, EntityCategory

from custom_components.bosch_buderus_heating import local_capacity_sensor as module
from custom_components.bosch_buderus_heating.local_api.catalog import (
    make_request,
    request_for_path,
)
from custom_components.bosch_buderus_heating.local_budget import LocalReadBudget
from custom_components.bosch_buderus_heating.local_polling import policy
from custom_components.bosch_buderus_heating.local_polling.capacity import (
    ReadCapacity,
    combine,
    needed_starts,
    possible_starts,
)
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    ResourceInventory,
)
from custom_components.bosch_buderus_heating.local_polling.policy import (
    PERIODS,
    PollClass,
    category,
    period,
    validate_interval,
)
from custom_components.bosch_buderus_heating.local_polling.service import (
    LocalPollingService,
)
from custom_components.bosch_buderus_heating.local_selection import (
    LocalSelection,
    paired_cloud_interval,
    signal_slows_when_unused,
)
from custom_components.bosch_buderus_heating.managed_local import _hourly_reason
from custom_components.bosch_buderus_heating.observations import pair_for_path
from tests.test_local_budget import Clock
from tests.test_local_probe import CONTEXT
from tests.test_managed_local import prepared as prepared
from tests.test_managed_local import ready

COMPONENT = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
GATEWAY = "000123"

HOURLY = (
    "SRC.RelativeTime",
    "SC.RTC.RelativeTimer",
    "SRC.CUHP.PC0ConnectedToLIN",
    "SRC.CUHP.PC1ConnectedToLIN",
    "SRC.CUHP.PC2ConnectedToLIN",
    "GWEEBUS.CommissioningStatus",
)
FIVE_MINUTES = (
    *(f"SC.HolidayNew.{slot}.State" for slot in range(1, 9)),
    "SC.HC1.HolidayMode",
    "SC.DHW1.HolidayModeNew",
    "SC.DHW1.HolidayAutoTD",
    "SC.HC1.FlowTempSetp",
    "SC.HC1.MaxFlowTempSetp",
    "SC.HC1.RTSD.CurrentRoomTempSetp",
    "SRC.HC1.FlowCtrl.ReqFlowTemp",
    "SRC.CUHP.EM.UsedLowerFlowTempSetp",
    "SRC.CUHP.EM.UsedUpperFlowTempSetp",
    "SRC.CUHP.HP1.MinCoolingTempSetpoint",
    "SC.DampOutdTemp",
    "SRC.CUHP.Stats.ControlUnit",
    "SRC.CUHP.HP1.Stats.CompressorCH",
    "SRC.CUHP.HP1.Stats.CompressorDHW",
    "SRC.CUHP.HP1.Stats.CompressorCooling",
    "SRC.CUHP.HP1.Stats.CompStartsCooling",
    "SC.SeasonOpt.Mode",
    "SRC.CUHP.SilentModeActive",
    "SC.HC1.FPD.Active",
    "SC.HC1.RTSD.PreventionEcoModeActive",
    "GWEEBUS.Status",
    "SRC.CUHP.HP1.CompressorStartTemp",
)
# Of the decision, but used by the calculated activity and the current COP to
# tell a cooling run: a 5-minute delay would count its start as heating.
KEPT_LIVE = ("SRC.CUHP.Cooling.Active",)
# States that can show a short event and measurements keep 60 s.
LIVE = (
    "SRC.CUHP.Cooling.Active",  # the calculated activity and the COP use it
    "SRC.CUHP.HP1.CompressorStatus",
    "SRC.CUHP.HMI.CompressorActive",
    "SRC.CUHP.HP1.FourwayValve",
    "SRC.CUHP.HP1.DHWValve",
    "SRC.RelayStatus.3WayValve",
    "SRC.CUHP.HP1.ExpansionValveActual",
    "SRC.CUHP.ElectricalHeaterStep1",
    "SRC.CUHP.HP1.CHPumpRelay",
    "SRC.CUHP.CH.HC1PumpRelay",
    "SRC.IntDHW.HeatUpActive",
    "SRC.CUHP.DHWExternBlocked",
    "SRC.CUHP.HP1.InverterOverheated",
    "SRC.CUHP.SmartGridMode",
    "SRC.CUHP.AirPurgeModeActive",
    "SRC.CUHP.HP1.Timer.CompressorRestart",
    "SRC.CUHP.HP1.DripPanTemp",
    "SRC.CUHP.HP1.CompressorPower",
    "SRC.OutdoorTemp",
)


def signal(name):
    return make_request(
        "/signals/{signalId}", parameters={"signalId": name}, signal_ids=(name,)
    )


def test_the_37_signals_of_the_decision_have_their_classes():
    # 36 of the 37 signals of the decision; the cooling state stays live.
    assert len(HOURLY) + len(FIVE_MINUTES) + len(KEPT_LIVE) == 37
    assert category(signal(KEPT_LIVE[0])) is PollClass.LIVE
    for name in HOURLY:
        request = signal(name)
        assert category(request) is PollClass.SYSTEM_METADATA, name
        assert period(request, 60) == 3600, name
    for name in FIVE_MINUTES:
        request = signal(name)
        assert category(request) in {
            PollClass.SETTINGS,
            PollClass.ENERGY,
            PollClass.DIAGNOSTICS,
        }, name
        assert period(request, 60) == 300, name


@pytest.mark.parametrize("name", LIVE)
def test_states_with_short_events_and_measurements_stay_live(name):
    request = signal(name)
    assert category(request) is PollClass.LIVE
    assert period(request, 60) == 60


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("SC.HC2.FlowTempSetp", 300),
        ("SC.HC4.RTSD.CurrentRoomTempSetp", 300),
        ("SRC.HC3.FlowCtrl.ReqFlowTemp", 300),
        ("SRC.CUHP.HP2.Stats.CompressorCH", 300),
        ("SRC.CUHP.HP2.CompressorStartTemp", 300),
        ("SC.DHW2.HolidayModeNew", 300),
        ("SC.HolidayNew.12.State", 300),
        ("SRC.CUHP.PC3ConnectedToLIN", 3600),
        # Not the same signal: no number, another name, three digits.
        ("SC.HCx.FlowTempSetp", 60),
        ("SC.HC1.FlowTempSetpoint", 60),
        ("XSC.HC1.FlowTempSetp", 60),
        ("SC.HC100.FlowTempSetp", 60),
        ("SC.HolidayNew.1.StateX", 60),
    ],
)
def test_numbered_signals_follow_the_class_of_number_one(name, expected):
    assert period(signal(name), 60) == expected


def test_a_paired_cloud_cap_never_applies_to_these_signals():
    """The cap of a paired cloud reading needs an entry of the pair catalog;
    no controller signal has one, so the slower class applies in full."""
    for name in (*HOURLY, *FIVE_MINUTES):
        path = f"/signals/{name}"
        assert pair_for_path(path) is None, name
        assert paired_cloud_interval(None, "target", path) is None, name
    # The cap itself never goes below 60 s, so even a cap is never faster
    # than the live pace of before.
    assert period(signal("SC.HC1.FlowTempSetp"), 60, 30) == 60


@pytest.mark.parametrize("configured", range(60, 901, 60))
def test_nothing_is_read_more_often_than_before(configured):
    """The slowest rule wins: the class, the configured interval and the
    hourly rule for unused signals; never faster than the live pace."""
    validate_interval(configured)
    for name in (*HOURLY, *FIVE_MINUTES, *LIVE):
        request = signal(name)
        before = max(PERIODS[PollClass.LIVE], configured)
        assert period(request, configured) >= before, name
        expected = max(PERIODS[category(request)], configured)
        assert period(request, configured) == expected, name


def test_hourly_rule_for_unused_signals_still_applies():
    disabled = frozenset(f"/signals/{name}" for name in (*HOURLY, *FIVE_MINUTES))
    use = SimpleNamespace(
        disabled_paths=lambda gateway: disabled,
        noted_paths=lambda gateway: frozenset(),
    )
    inventory = ResourceInventory(
        CONTEXT.identity,
        60,
        floor=lambda request: (
            3600 if _hourly_reason(use, GATEWAY, request, None) else None
        ),
    )
    for name in (*HOURLY, *FIVE_MINUTES):
        request = signal(name)
        counter = not signal_slows_when_unused(request.path)
        # Counters keep their pace when unused: now 5 min instead of 60 s.
        assert inventory.period(request) == (300 if counter else 3600), name
    assert not signal_slows_when_unused("/signals/SRC.CUHP.HP1.Stats.CompressorCH")


def test_the_policy_revision_covers_the_signal_classes():
    assert "SC.HC{n}.FlowTempSetp" in policy.SIGNAL_CLASSES
    assert any(
        pattern.fullmatch("SC.HC1.FlowTempSetp")
        for pattern, _kind in policy._SIGNAL_PATTERNS
    )


# The read capacity.


def _inventory(intervals):
    """An inventory with one confirmed reading per given class period."""
    inventory = ResourceInventory(CONTEXT.identity, 60)
    names = [f"SRC.Review.Value{index}" for index in range(len(intervals))]
    inventory.signal_ids = frozenset(names)
    by_name = dict(zip(names, intervals, strict=True))
    inventory._floor = lambda request: by_name.get(
        request.path.removeprefix("/signals/")
    )
    for name in names:
        record = inventory.add(signal(name), 0)
        record.confirmed = True
    return inventory


def test_needed_starts_count_confirmed_active_readings_with_their_period():
    inventory = _inventory([60, 60, 300, 3600])
    assert needed_starts(inventory) == pytest.approx(2 + 0.2 + 1 / 60)
    # Not yet confirmed or no longer listed: not part of the plan.
    unconfirmed = inventory.add(request_for_path("/heatSources/systemPressure"), 0)
    assert not unconfirmed.confirmed
    record = next(iter(inventory.records.values()))
    record.active = False
    assert needed_starts(inventory) == pytest.approx(1 + 0.2 + 1 / 60)


def test_reference_plant_before_and_after():
    """137 starts per minute at a spacing of 400 ms: 142.5 possible, 96 %."""
    before = ReadCapacity(137, possible_starts(0.4), 0.4, 0.267, False)
    assert before.possible == pytest.approx(142.5)
    assert before.percent == 96
    after = ReadCapacity(137 - 30 * 0.8 - 6 * (1 - 1 / 60), 142.5, 0.4, 0.267, False)
    assert after.needed == pytest.approx(107.1)
    assert after.percent == 75


def test_percent_is_not_capped_at_100():
    capacity = ReadCapacity(137, possible_starts(0.5), 0.5, 0.33, False)
    assert capacity.possible == pytest.approx(114)
    assert capacity.percent == 120
    assert ReadCapacity(1, 0, 1.0, None, True).percent == 0
    assert possible_starts(0) == 0


def test_capacity_follows_the_spacing_and_the_brake_with_a_fake_clock():
    clock = Clock()
    budget = LocalReadBudget(CONTEXT, clock=clock)
    inventory = _inventory([60] * 100)
    service = SimpleNamespace(budget=budget, inventory=inventory)
    capacity = LocalPollingService.read_capacity(service)
    # No answer yet: the base spacing of 200 ms.
    assert capacity.start_gap == pytest.approx(0.2)
    assert capacity.possible == pytest.approx(285)
    assert capacity.median_response is None and capacity.brake_active is False
    assert capacity.percent == 35
    for _ in range(32):
        budget.observe(0.3)
    capacity = LocalPollingService.read_capacity(service)
    assert capacity.start_gap == pytest.approx(0.45)
    assert capacity.median_response == pytest.approx(0.3)
    assert capacity.percent == round(100 / (57 / 0.45) * 100)
    budget.brake("timeout")
    braked = LocalPollingService.read_capacity(service)
    assert braked.brake_active is True
    assert braked.start_gap == pytest.approx(0.9)
    assert braked.percent == 158  # above 100: the plan no longer fits
    assert braked.attributes() == {
        "needed_starts_per_minute": 100.0,
        "possible_starts_per_minute": 63.3,
        "start_gap_ms": 900,
        "median_response_ms": 300.0,
        "brake_active": True,
    }
    assert braked.diagnostics() == {"percent": 158, **braked.attributes()}
    clock.advance(301)
    assert LocalPollingService.read_capacity(service).brake_active is False


def test_several_local_accesses_of_a_gateway_add_up():
    first = ReadCapacity(60, 285, 0.2, 0.05, False)
    second = ReadCapacity(30, 142.5, 0.4, None, True)
    both = combine([first, second])
    assert both == ReadCapacity(90, 142.5, 0.4, 0.05, True)
    assert both.percent == 63
    assert combine([first]) is first
    assert combine([]) is None
    assert combine([second, second]).median_response is None


async def test_running_local_access_reports_its_capacity(hass, prepared):
    p = prepared
    await ready(hass, p)
    source = p.runtime.connection_driver("local").sources["local"]
    capacity = source.read_capacity()
    assert capacity is not None
    assert capacity.needed == pytest.approx(1.0)  # the one hinted reading
    assert capacity.possible == pytest.approx(285)
    report = source.diagnostics()["read_capacity"]
    assert report["percent"] == 0 and report["needed_starts_per_minute"] == 1.0
    assert LocalSelection(p.runtime, p.target).read_capacity() == capacity
    await source.close()
    assert source.read_capacity() is None
    assert source.diagnostics()["read_capacity"] is None
    assert LocalSelection(p.runtime, p.target).read_capacity() is None


def test_selection_without_local_access_or_runtime_driver():
    runtime = SimpleNamespace(snapshot=SimpleNamespace())
    selection = LocalSelection(runtime, "target")
    selection._local_bindings = lambda: ["local"]
    assert selection.read_capacity() is None
    capacity = ReadCapacity(10, 100, 0.57, 0.38, False)
    runtime.source_driver = lambda binding: SimpleNamespace(
        read_capacity=lambda: capacity
    )
    assert selection.read_capacity() is capacity
    # An iCom or any other driver without the figure: none.
    runtime.source_driver = lambda binding: SimpleNamespace()
    assert selection.read_capacity() is None


# The sensor.


def _coordinator(capacity):
    selection = SimpleNamespace(read_capacity=lambda: capacity[0])
    return SimpleNamespace(
        gateway=SimpleNamespace(gateway_id=GATEWAY), local_selection=selection
    )


def test_sensor_shows_the_percent_and_fixed_attributes(monkeypatch):
    monkeypatch.setattr(
        module.CoordinatorEntity, "__init__", lambda self, coordinator: None
    )
    holder = [ReadCapacity(137, 142.5, 0.4, 0.267, False)]
    coordinator = _coordinator(holder)
    sensor = module.LocalReadCapacitySensor(coordinator)
    sensor.coordinator = coordinator
    assert sensor.unique_id == f"{GATEWAY}:local_read_capacity"
    assert sensor.translation_key == "local_read_capacity"
    assert sensor.entity_category is EntityCategory.DIAGNOSTIC
    assert sensor.native_unit_of_measurement == PERCENTAGE
    assert sensor.state_class == "measurement"
    assert sensor.entity_registry_enabled_default is True
    assert sensor.available is False  # before the first update
    sensor._evaluate()
    assert sensor.available is True and sensor.native_value == 96
    assert sensor.extra_state_attributes == {
        "needed_starts_per_minute": 137,
        "possible_starts_per_minute": 142.5,
        "start_gap_ms": 400,
        "median_response_ms": 267.0,
        "brake_active": False,
    }
    holder[0] = None  # the local access stopped
    sensor._evaluate()
    assert sensor.available is False
    assert sensor.native_value is None and sensor.extra_state_attributes is None
    sensor.coordinator = SimpleNamespace(
        gateway=coordinator.gateway, local_selection=None
    )
    sensor._evaluate()
    assert sensor.available is False


async def test_sensor_is_added_only_with_a_running_local_access(hass):
    from homeassistant.helpers import entity_registry as er

    from custom_components.bosch_buderus_heating.const import DOMAIN
    from tests.ha_test_helpers import MockConfigEntry

    holder = [None]
    listeners = []
    coordinator = _coordinator(holder)
    coordinator.hass = hass
    coordinator.async_add_listener = lambda listener: (
        listeners.append(listener) or (lambda: None)
    )
    unloads = []
    entry = SimpleNamespace(async_on_unload=unloads.append)
    added = []
    module.track_local_read_capacity_sensor(entry, coordinator, added.extend)
    assert not added and len(listeners) == 1
    listeners[0]()  # an update without a local access
    assert not added
    holder[0] = ReadCapacity(1, 285, 0.2, None, False)
    listeners[0]()
    assert len(added) == 1
    assert isinstance(added[0], module.LocalReadCapacitySensor)
    listeners[0]()
    assert len(added) == 1  # once only
    # An entity in the registry is added also before the access runs.
    config = MockConfigEntry(domain=DOMAIN)
    config.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{GATEWAY}:local_read_capacity",
        config_entry=config,
    )
    holder[0] = None
    again = []
    module.track_local_read_capacity_sensor(entry, coordinator, again.extend)
    assert len(again) == 1


def test_name_icon_and_attributes_are_translated_in_every_language():
    strings = json.loads((COMPONENT / "strings.json").read_text(encoding="utf-8"))
    english = strings["entity"]["sensor"]["local_read_capacity"]
    assert english["name"] == "Local read capacity used"
    attributes = set(english["state_attributes"])
    assert attributes == set(ReadCapacity(1, 1, 1, 1, False).attributes())
    files = sorted((COMPONENT / "translations").glob("*.json"))
    assert len(files) >= 19
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        entry = data["entity"]["sensor"]["local_read_capacity"]
        assert entry["name"].strip(), path.name
        assert set(entry["state_attributes"]) == attributes, path.name
        assert all(
            item["name"].strip() for item in entry["state_attributes"].values()
        ), path.name
        if path.stem == "de":
            assert entry["name"] == "Lokale Lesekapazität belegt"
        if path.stem == "en":
            assert entry == english
        if path.stem not in {"en"}:
            assert entry["name"] != english["name"], path.name
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    assert icons["entity"]["sensor"]["local_read_capacity"] == {"default": "mdi:gauge"}
