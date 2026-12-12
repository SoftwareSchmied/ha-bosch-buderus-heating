"""LAT01: slower signal classes (the load of the read tracks: test_lat01b_tracks)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating.local_api.catalog import make_request
from custom_components.bosch_buderus_heating.local_polling import policy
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
from custom_components.bosch_buderus_heating.local_selection import (
    paired_cloud_interval,
    signal_slows_when_unused,
)
from custom_components.bosch_buderus_heating.managed_local import _hourly_reason
from custom_components.bosch_buderus_heating.observations import pair_for_path
from tests.test_local_probe import CONTEXT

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
