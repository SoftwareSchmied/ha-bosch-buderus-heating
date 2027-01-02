"""MOD-01 ConfigurationModel (plan 8.4; package OA-3).

Random sequences in the profile of the run (tests/models/framework.py),
scripted tours that reach each invariant on purpose, the test-only row
``dummy_cloud`` through the same model (the frame of AK-43), and a check
that the model finds a save that lets two clouds serve one plant (M-01).
Package OA-T1c adds the stop before the flush (INV-41) and the second entry
on the gateway (G3).
"""

from __future__ import annotations

from copy import deepcopy

import pytest

from custom_components.bosch_buderus_heating import access_commands, save_rules
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationError,
    load_configuration,
)
from custom_components.bosch_buderus_heating.plant_access import plant_gateway
from tests.models import configuration_model
from tests.models.configuration_model import (
    WEB,
    ConfigurationModel,
    DummyCloudModel,
    registered,
)
from tests.models.framework import InvariantBroken, run_model


def _plant_alone(model: ConfigurationModel) -> None:
    """OL, then L that comes from it (T09, T18), with released versions
    switching the binding of the other cloud (OA-M-21)."""
    model.add_local()
    model.add_cloud(access_on=False, binding_on=True)
    assert model.remove_access("app")
    assert model.switch_access_to(WEB, True)
    # OA-4b: a new key (refused for any kind without a key).
    assert model.replace_key_with("90") is (model.cloud.kind == "open_web_api")
    assert model.switch_binding_to(WEB, False)
    model.edit_as_released_version(WEB, True)
    model.edit_as_released_version(WEB, False)
    assert model.switch_access_to(WEB, False)
    assert model.remove_access(WEB)
    model.restart()
    assert model.minor == 3


def _conflict(model: ConfigurationModel) -> None:
    """A released version makes two clouds serve one plant; this version
    keeps any save that adds nothing and refuses only the new conflict."""
    model.add_cloud(access_on=True, binding_on=False)
    model.edit_as_released_version(WEB, True)
    assert model.competing(model.data, model.options)
    model.unchanged_save()
    assert model.set_role_to("app", "reserve")
    assert not model.competing(model.data, model.options)
    assert model.set_role_to("app", "later_role")
    assert not model.set_role_to("app", None)
    assert model.switch_access_to(WEB, False)
    assert model.set_role_to("app", None)
    assert not model.switch_access_to(WEB, True)
    model.add_local()
    model.restart()


def _crash(model: ConfigurationModel) -> None:
    """Stops before the flush (INV-41) of each change, a second entry on the
    gateway (G3) and the switches of the other cloud (switch_off/switch_on)."""
    model.crash("add_cloud")
    model.add_cloud(access_on=False, binding_on=True)
    model.crash("add_local")
    model.switch_access_to(WEB, True)
    model.crash("replace_key")
    model.crash("remove")
    model.second_entry_claims_gateway()
    model.edit_as_released_version(WEB, True)
    model.crash("add_local")
    model.restart()


def test_mod_01_the_configuration_model_holds_its_invariants() -> None:
    """MOD-01, OA-M-17: random sequences of the dialogs' commands and of
    edits by a released version; every invariant after every step, and
    every claim of the model is checked by the run or the scripted tours."""
    ConfigurationModel.ever_checked.clear()
    run_model(ConfigurationModel)
    for tour in (_plant_alone, _conflict, _crash):
        tour(ConfigurationModel())
    assert ConfigurationModel.ever_checked == set(ConfigurationModel.claims)


@pytest.mark.parametrize("tour", [_plant_alone, _conflict, _crash])
def test_mod_01_the_scripted_tours_reach_every_invariant(tour) -> None:
    """MOD-01, OA-M-17, OA-M-21: the plant of the other cloud alone (OL, L
    from OL) and the conflict made by a released version, step by step."""
    model = ConfigurationModel()
    tour(model)
    expected = {"INV-03", "INV-07", "INV-18", "INV-26", "K06"}
    expected |= {
        _plant_alone: {"INV-20", "KEY"},
        _conflict: {"INV-32", "SEN"},
        _crash: {"INV-41", "G3"},
    }[tour]
    assert expected <= model.checked


def test_mod_01_the_test_only_row_runs_through_the_model() -> None:
    """MOD-01 (variant), frame of AK-43: the row ``dummy_cloud``, known only
    to the registry, its credential check and its seniority, runs through
    the same model, the tours included; the code under test is unchanged."""
    with registered():
        DummyCloudModel.ever_checked.clear()
        run_model(DummyCloudModel)
        for tour in (_plant_alone, _conflict, _crash):
            tour(DummyCloudModel())
        assert DummyCloudModel.ever_checked == set(DummyCloudModel.claims)


def test_mod_01_the_model_finds_two_serving_clouds(monkeypatch) -> None:
    """MOD-01 (M-01): with the save rules switched off, the tour of the
    conflict stores a second active cloud and the model says so."""
    monkeypatch.setattr(save_rules, "SAVE_RULES", ())
    with pytest.raises(InvariantBroken, match="INV-03"):
        _conflict(ConfigurationModel())


def test_mod_01_the_model_finds_a_plant_without_its_mark(monkeypatch) -> None:
    """MOD-01: a projection without the marks of INV-20 is found at once."""
    from custom_components.bosch_buderus_heating import storage_compat

    monkeypatch.setattr(storage_compat, "_mark_local_plants", lambda *args: None)
    with pytest.raises(InvariantBroken, match="INV-20"):
        _plant_alone(ConfigurationModel())


def test_mod_01_the_model_finds_access_state_left_by_a_stop(monkeypatch) -> None:
    """MOD-01, OA-T1c-S14: a start cleanup that keeps the state of every
    access (it reads no entry) leaves the state of the access the stop
    before the flush wrote; the model says so (INV-41)."""
    from tests.models import configuration_model

    monkeypatch.setattr(configuration_model, "gate_store_ids", lambda *args: None)
    with pytest.raises(InvariantBroken, match="INV-41"):
        ConfigurationModel().crash("add_cloud")


def test_mod_01_the_model_finds_a_second_entry_that_changes_the_first(
    monkeypatch,
) -> None:
    """MOD-01, OA-T1c-S15: a load of the second entry that writes into the
    data it was given changes the first entry; the model says so (G3)."""
    from tests.models import configuration_model

    real = configuration_model.load_configuration

    def writing(owner, data, options, **kwargs):
        snapshot = real(owner, data, options, **kwargs)
        if owner == configuration_model.SECOND_OWNER:
            model.data["revision"] = int(model.data["revision"]) + 1
        return snapshot

    model = ConfigurationModel()
    model.add_cloud(access_on=False, binding_on=True)
    monkeypatch.setattr(configuration_model, "load_configuration", writing)
    with pytest.raises(InvariantBroken, match="G3"):
        model.second_entry_claims_gateway()


def test_mod_01_the_cloud_change_refuses_a_gateway_of_another_entry() -> None:
    """MOD-01, OA-T1c-S26 (G3, RV-OA-T1c K1): the cloud change refuses to
    bind a gateway another entry holds: the second entry of the model names
    the gateway as the first does, so the command on the second entry
    (held_elsewhere, looked up by its caller from the first) refuses with
    cloud_target_owned and stores nothing."""
    model = ConfigurationModel()
    model.add_cloud(access_on=False, binding_on=True)
    model.second_entry_claims_gateway()
    second = load_configuration(
        configuration_model.SECOND_OWNER,
        deepcopy(model.data),
        deepcopy(model.options),
        minor_version=model.minor,
    )
    first = load_configuration(
        "first",
        deepcopy(model.data),
        deepcopy(model.options),
        minor_version=model.minor,
    )
    gateway = model.plant_gateway()
    held = any(
        plant_gateway(target.kind, target.to_data()) == gateway
        for target in first.targets.values()
    )
    request = access_commands.CloudChangeRequest(
        configuration_model.plant_target(model.data),
        "open_web_api",
        binding_id="binding_second",
        check=access_commands.CloudCheck(0.0, True, "k40"),
        held_elsewhere=held,
    )
    with pytest.raises(ConfigurationError, match=access_commands.TARGET_OWNED):
        access_commands.plan_cloud_change(second, request)
