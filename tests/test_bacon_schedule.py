"""L-35: the schedule of an air purifier, read only."""

from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating.bacon import schedule
from custom_components.bosch_buderus_heating.bacon.models import BaconError
from custom_components.bosch_buderus_heating.bacon.schedule_entities import (
    BaconPurifierSchedule,
    track_schedules,
)
from tests.test_bacon_purifier import configured
from tests.test_bacon_session import emit

CONFIG = {
    "env": "prod",
    "type": "weekly",
    "tz": "Europe/Berlin",
    "on": True,
    "idx": 1,
    "unknown": "dropped",
    "schedules": [
        {"name": "private title", "mode": "auto", "days": [[480, 1], [1320, 0]]},
        {"name": "another title", "mode": "sleep", "days": {"mon": [600]}},
    ],
}


def shadow(config, version=1):
    return {"state": {"reported": config}, "version": version}


def scope():
    return SimpleNamespace(async_on_unload=lambda item: None)


def test_configuration_from_a_shadow_or_itself():
    expected = {key: CONFIG[key] for key in schedule.FIELDS}
    assert schedule.configuration(shadow(CONFIG)) == expected
    assert schedule.configuration(CONFIG) == expected
    assert schedule.configuration({"state": {"desired": {"on": False}}}) == {}
    assert schedule.configuration({"state": []}) is None
    assert schedule.configuration({"state": {"reported": "on"}}) is None


@pytest.mark.parametrize(
    "value,expected", [(True, True), (False, False), (1, None), ("true", None)]
)
def test_switched_on_is_only_a_boolean(value, expected):
    assert schedule.switched_on({"on": value}) is expected
    assert schedule.switched_on(None) is None


@pytest.mark.parametrize("value,expected", [(0, 0), (3, 3), (-1, None), (True, None)])
def test_active_index(value, expected):
    assert schedule.active_index({"idx": value}) == expected


def test_schedules_drop_names_and_stay_bounded():
    shown = schedule.schedules(CONFIG)
    assert shown == [
        {"mode": "auto", "days": [[480, 1], [1320, 0]]},
        {"mode": "sleep", "days": {"mon": [600]}},
    ]
    assert "private title" not in repr(shown)
    deep: object = 1
    for _ in range(10):
        deep = [deep]
    odd = {
        "schedules": [
            {"mode": "x" * 49, "days": deep},
            {"mode": "a\nb", "days": [float("nan"), 1.5, object(), {"name": "n"}]},
            {"mode": "ok", "days": list(range(100))},
            "not a schedule",
        ]
    }
    first, second, third = schedule.schedules(odd)
    assert first["mode"] is None
    assert "1" not in repr(first["days"])
    assert second == {"mode": None, "days": [None, 1.5, None, {}]}
    assert len(third["days"]) == schedule.MAX_ITEMS
    assert schedule.schedules({"schedules": "none"}) == []
    assert schedule.schedules({}) == []


def test_only_purifiers_are_offered():
    account, _fan, _data = configured()
    assert schedule.offered(account.devices["serial-A"])
    from tests.test_bacon_dry import configured as dry

    other, _dry, _ = dry()
    assert not schedule.offered(other.devices["serial-A"])


def test_the_session_keeps_the_latest_schedule():
    account, _fan, _data = configured()
    device = account.devices["serial-A"]
    assert device.schedule is None
    emit(account, schedule.GET + "/accepted", shadow(CONFIG))
    assert device.schedule["on"] is True and device.schedule["idx"] == 1
    assert "unknown" not in device.schedule
    assert device.schedule_generation == account.generation
    # A change merges into what is known.
    emit(account, schedule.UPDATE + "/accepted", shadow({"on": False}, 2))
    assert device.schedule["on"] is False and device.schedule["idx"] == 1
    # A retained answer is ignored.
    emit(account, schedule.GET + "/accepted", shadow({"on": True}), retained=True)
    assert device.schedule["on"] is False
    with pytest.raises(BaconError):
        emit(account, schedule.GET + "/accepted", {"state": "broken"})
    assert device.schedule["on"] is False


def test_a_schedule_is_no_sign_of_life():
    account, _fan, _data = configured()
    device = account.devices["serial-A"]
    device.alive_at = 1.0
    emit(account, schedule.GET + "/accepted", shadow(CONFIG))
    assert device.alive_at == 1.0


def test_a_new_model_drops_the_schedule():
    account, _fan, data = configured()
    device = account.devices["serial-A"]
    emit(account, schedule.GET + "/accepted", shadow(CONFIG))
    info = {**data["info"], "timestamp": data["info"]["timestamp"] + 1}
    info["appliance"] = {"type": "air_1001i_v2 other profile"}
    emit(account, "topics/info", info)
    assert device.schedule is None


def test_the_binary_sensor():
    account, _fan, _data = configured()
    sensor = BaconPurifierSchedule(account, "serial-A")
    assert not sensor.available and sensor.is_on is None
    assert sensor.extra_state_attributes is None
    assert not sensor.entity_registry_enabled_default
    assert sensor.entity_category == "diagnostic"
    assert sensor.translation_key == "bacon_purifier_schedule"
    assert "schedules" in sensor._unrecorded_attributes
    assert sensor.unique_id.endswith(":purifier_schedule")
    emit(account, schedule.GET + "/accepted", shadow(CONFIG))
    assert sensor.available and sensor.is_on is True
    assert sensor.extra_state_attributes == {
        "active_schedule": 1,
        "schedules": schedule.schedules(CONFIG),
    }
    emit(account, schedule.UPDATE + "/accepted", shadow({"on": "yes"}, 2))
    assert not sensor.available and sensor.extra_state_attributes is None
    emit(account, schedule.UPDATE + "/accepted", shadow({"on": False}, 3))
    assert sensor.is_on is False
    emit(account, "topics/info", {"timestamp": 9, "online": False})
    assert not sensor.available


def test_a_schedule_of_an_earlier_connection_is_not_shown():
    account, _fan, _data = configured()
    emit(account, schedule.GET + "/accepted", shadow(CONFIG))
    sensor = BaconPurifierSchedule(account, "serial-A")
    assert sensor.available
    account.devices["serial-A"].schedule_generation -= 1
    assert not sensor.available


def test_the_entity_is_added_once_answered():
    account, _fan, _data = configured()
    added = []
    track_schedules(scope(), account, added.extend)
    assert added == []
    emit(account, schedule.GET + "/accepted", shadow(CONFIG))
    emit(account, schedule.UPDATE + "/accepted", shadow({"on": False}, 2))
    assert len(added) == 1
    from tests.test_bacon_dry import configured as dry

    other, _dry, _ = dry()
    emit(other, schedule.GET + "/accepted", shadow(CONFIG))
    more = []
    track_schedules(scope(), other, more.extend)
    assert more == []
