"""MOD-01 ConfigurationModel (plan 8.4; package OA-3).

Random sequences in the profile of the run (tests/models/framework.py),
scripted tours that reach each invariant on purpose, the test-only row
``dummy_cloud`` through the same model (the frame of AK-43), and a check
that the model finds a save that lets two clouds serve one plant (M-01).
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating import save_rules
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


def test_mod_01_the_configuration_model_holds_its_invariants() -> None:
    """MOD-01, OA-M-17: random sequences of the dialogs' commands and of
    edits by a released version; every invariant after every step, and
    every claim of the model is checked by the run or the scripted tours."""
    ConfigurationModel.ever_checked.clear()
    run_model(ConfigurationModel)
    for tour in (_plant_alone, _conflict):
        tour(ConfigurationModel())
    assert ConfigurationModel.ever_checked == set(ConfigurationModel.claims)


@pytest.mark.parametrize("tour", [_plant_alone, _conflict])
def test_mod_01_the_scripted_tours_reach_every_invariant(tour) -> None:
    """MOD-01, OA-M-17, OA-M-21: the plant of the other cloud alone (OL, L
    from OL) and the conflict made by a released version, step by step."""
    model = ConfigurationModel()
    tour(model)
    expected = {"INV-03", "INV-07", "INV-18", "INV-26", "K06"}
    expected |= {"INV-32", "SEN"} if tour is _conflict else {"INV-20", "KEY"}
    assert expected <= model.checked


def test_mod_01_the_test_only_row_runs_through_the_model() -> None:
    """MOD-01 (variant), frame of AK-43: the row ``dummy_cloud``, known only
    to the registry, its credential check and its seniority, runs through
    the same model, the tours included; the code under test is unchanged."""
    with registered():
        DummyCloudModel.ever_checked.clear()
        run_model(DummyCloudModel)
        for tour in (_plant_alone, _conflict):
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
