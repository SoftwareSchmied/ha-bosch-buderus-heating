"""X146: the survey of an iCom gateway's tree and the masking of path parts.

Pure logic on a synthetic tree: what is read, in which order and how far,
how 403, 404, unusable answers and the bounds end up in the diagnostics, and
that the diagnostics hold masked paths and codes only, never a value.
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating import icom_inventory as module
from custom_components.bosch_buderus_heating.icom_client import IcomError, IcomProblem
from custom_components.bosch_buderus_heating.icom_inventory import (
    CANDIDATES,
    TreeInventory,
    result_code,
)
from custom_components.bosch_buderus_heating.pointt.redaction import (
    diagnostic_resource_path,
    identifier_like,
    masked_path,
    resource_path_template,
)

SERIAL = "123456789"
UUID = "1b4e28ba-2fa1-11d2-883f-0016d3cca427"


def directory(path: str, *children: str) -> dict[str, object]:
    return {
        "id": path,
        "type": "refEnum",
        "references": [{"id": f"{path}/{child}", "uri": "x"} for child in children],
    }


def value(path: str, **extra: object) -> dict[str, object]:
    return {
        "id": path,
        "type": "floatValue",
        "value": 47.25,
        "unitOfMeasure": "C",
        "writeable": 0,
        **extra,
    }


TREE: dict[str, dict[str, object]] = {
    "/heatSources": directory("/heatSources", "hs1", "sensors", SERIAL),
    "/heatSources/hs1": directory("/heatSources/hs1", "flameStatus", "TB0"),
    "/heatSources/hs1/TB0": value("/heatSources/hs1/TB0"),
    "/heatSources/sensors": directory("/heatSources/sensors", "compressorTemp"),
    "/heatSources/sensors/compressorTemp": value("/heatSources/sensors/compressorTemp"),
    f"/heatSources/{SERIAL}": value(f"/heatSources/{SERIAL}"),
    "/heatSources/applianceSupplyTemperature": value(
        "/heatSources/applianceSupplyTemperature", writeable=1, unitOfMeasure="°C"
    ),
    "/heatingCircuits": directory("/heatingCircuits", "hc1", "hc2"),
    "/heatingCircuits/hc1": directory("/heatingCircuits/hc1", "operationMode"),
    "/heatingCircuits/hc1/operationMode": {
        "id": "/heatingCircuits/hc1/operationMode",
        "type": "stringValue",
        "value": "private-mode-text",
        "allowedValues": ["auto", "manual"],
        "writeable": 1,
    },
    "/heatingCircuits/hc2": directory("/heatingCircuits/hc2"),
    "/heatingCircuits/hc2/pumpModulation": value(
        "/heatingCircuits/hc2/pumpModulation", unitOfMeasure="%"
    ),
    "/dhwCircuits": directory("/dhwCircuits", "dhw1"),
    "/dhwCircuits/dhw1": directory("/dhwCircuits/dhw1", "input2"),
    "/dhwCircuits/dhw1/input2": value("/dhwCircuits/dhw1/input2"),
    "/system": directory("/system", "a"),
    "/system/a": directory("/system/a", "b"),
    "/system/a/b": directory("/system/a/b", "c"),
    "/system/a/b/c": directory("/system/a/b/c", "d"),
    "/system/a/b/c/d": directory("/system/a/b/c/d", "e"),
    "/system/a/b/c/d/e": directory("/system/a/b/c/d/e", "f"),
    "/gateway": directory("/gateway", "uuid", UUID),
    "/gateway/uuid": {"id": "/gateway/uuid", "type": "stringValue", "value": SERIAL},
    "/recordings": directory("/recordings", "heatSources", "system"),
}
FORBIDDEN = {
    "/heatSources/hs1/flameStatus",
    f"/gateway/{UUID}",
    "/heatSources/sensors/collectorInTemp",
}


def run(
    inventory: TreeInventory,
    tree: dict[str, dict[str, object]] = TREE,
    failing: dict[str, IcomProblem] | None = None,
    cloud_forbidden: tuple[str, ...] = (),
) -> list[str]:
    """Read until the survey ends; returns the paths read in order."""
    read: list[str] = []
    inventory.begin(0.0, "2026-12-01T00:00:00+00:00", cloud_forbidden=cloud_forbidden)
    while (path := inventory.next_path(float(len(read)))) is not None:
        read.append(path)
        problem = (failing or {}).get(path)
        if problem is not None:
            if inventory.failed(path, problem.value):
                inventory.abort(float(len(read)), "failure_series")
            continue
        if path in tree:
            inventory.answered(path, tree[path])
        else:
            code = "http_403" if path in FORBIDDEN else "http_404"
            inventory.refused(path, code)
    return read


def entries(inventory: TreeInventory, **kwargs: object) -> dict[str, dict]:
    report = inventory.diagnostics(10.0, **kwargs)  # type: ignore[arg-type]
    return {item["path"]: item for item in report["paths"]}


def test_the_survey_walks_the_directories_and_reads_the_candidates() -> None:
    inventory = TreeInventory()
    read = run(inventory)
    # The candidates first, also those no directory names.
    assert read[: len(CANDIDATES)] == list(CANDIDATES)
    assert "/heatSources/hs1/TB0" in read
    assert "/heatSources/sensors/compressorTemp" in read
    # Per heating circuit the directory lists: its pump modulation.
    assert "/heatingCircuits/hc1/pumpModulation" in read
    assert "/heatingCircuits/hc2/pumpModulation" in read
    # The recordings by name only, the error list not at all.
    assert "/recordings" in read
    assert not any(path.startswith("/recordings/") for path in read)
    assert "/notifications" not in read
    assert len(read) == len(set(read))
    report = inventory.diagnostics(10.0)
    assert report["last_run"]["end_reason"] == "complete"
    assert report["last_run"]["paths_read"] == len(read)
    assert report["recordings_names"] == ["heatSources", "system"]
    assert report["running"] is False


def test_the_diagnostics_note_result_type_unit_and_writability_only() -> None:
    inventory = TreeInventory()
    run(inventory)
    shown = entries(inventory)
    supply = shown["/heatSources/applianceSupplyTemperature"]
    assert supply == {
        "path": "/heatSources/applianceSupplyTemperature",
        "result": "ok",
        "type": "floatValue",
        "unit": "°C",
        "writeable": True,
        "children": None,
        "listed": False,
        "candidate": True,
        "cloud_forbidden": False,
    }
    assert shown["/heatingCircuits/hc1"]["children"] == 1
    assert shown["/heatingCircuits/hc1/operationMode"]["type"] == "stringValue"
    assert shown["/heatSources/hs1/flameStatus"]["result"] == "http_403"
    assert shown["/heatSources/sensors/collectorOutTemp"]["result"] == "http_404"
    assert shown["/heatSources/sensors/collectorOutTemp"]["listed"] is False
    assert shown["/heatSources/hs1/TB0"]["listed"] is True
    text = repr(inventory.diagnostics(10.0))
    # Never a value, an allowed value, an ID or a serial number.
    for secret in ("47.25", "private-mode-text", "manual", SERIAL, UUID, "0016d3"):
        assert secret not in text


def test_circuit_names_stay_visible_and_identifiers_are_masked() -> None:
    inventory = TreeInventory()
    run(inventory)
    shown = entries(inventory)
    for path in (
        "/heatingCircuits/hc1",
        "/heatSources/hs1/TB0",
        "/dhwCircuits/dhw1/input2",
        "/heatingCircuits/hc2/pumpModulation",
    ):
        assert path in shown
    assert "/heatSources/{id}" in shown
    assert "/gateway/{id}" in shown


def test_paths_the_cloud_refused_are_read_and_marked() -> None:
    inventory = TreeInventory()
    read = run(inventory, cloud_forbidden=tuple(FORBIDDEN))
    # Read right after the candidates, before the roots.
    assert read.index(f"/gateway/{UUID}") < read.index("/heatSources")
    shown = entries(inventory)
    assert shown["/heatSources/hs1/flameStatus"]["cloud_forbidden"] is True
    assert shown["/gateway/{id}"]["cloud_forbidden"] is True
    assert shown["/heatingCircuits/hc1"]["cloud_forbidden"] is False
    # A refusal the cloud reports after the survey is marked too.
    later = entries(inventory, cloud_forbidden=("/heatingCircuits/hc1",))
    assert later["/heatingCircuits/hc1"]["cloud_forbidden"] is True


def test_the_depth_is_bounded() -> None:
    inventory = TreeInventory()
    read = run(inventory)
    assert "/system/a/b/c/d/e" in read
    assert "/system/a/b/c/d/e/f" not in read
    assert inventory.diagnostics(10.0)["last_run"]["depth_limit_skipped"] == 1


def test_the_number_of_reads_is_bounded(monkeypatch) -> None:
    monkeypatch.setattr(module, "MAX_PATHS", 12)
    inventory = TreeInventory()
    read = run(inventory)
    assert len(read) == 12
    last = inventory.diagnostics(10.0)["last_run"]
    assert last["end_reason"] == "limit_reached"
    assert last["not_read"] > 0


def test_a_series_of_unusable_answers_ends_the_survey() -> None:
    inventory = TreeInventory()
    failing = {path: IcomProblem.HTTP_ERROR for path in CANDIDATES[:3]}
    read = run(inventory, failing=failing)
    assert read == list(CANDIDATES[:3])
    last = inventory.diagnostics(10.0)["last_run"]
    assert last["end_reason"] == "failure_series"
    assert last["by_result"] == {"http_error": 3}


def test_an_answer_in_between_starts_the_series_again() -> None:
    inventory = TreeInventory()
    failing = {CANDIDATES[0]: IcomProblem.EMPTY, CANDIDATES[1]: IcomProblem.EMPTY}
    failing[CANDIDATES[3]] = IcomProblem.EMPTY
    run(inventory, failing=failing)
    assert inventory.diagnostics(10.0)["last_run"]["end_reason"] == "complete"


def test_the_schedule_starts_after_recognition_and_repeats_daily() -> None:
    inventory = TreeInventory()
    assert not inventory.wanted(1e9)
    inventory.recognised(100.0)
    inventory.recognised(500.0)  # later checks change nothing
    assert inventory.due == 100.0 + module.START_DELAY
    assert not inventory.wanted(100.0 + module.START_DELAY - 1)
    assert inventory.wanted(100.0 + module.START_DELAY)
    inventory.begin(1000.0, "t")
    assert inventory.due == 1000.0 + module.PERIOD
    assert inventory.wanted(1001.0)  # running
    inventory.abort(1002.0, "paused")
    # Aborted: the next attempt at the next date, what was read is kept.
    assert not inventory.wanted(1003.0)
    assert inventory.wanted(1000.0 + module.PERIOD)
    report = inventory.diagnostics(1003.0)
    assert report["last_run"]["end_reason"] == "paused"
    assert report["next_in_seconds"] == round(module.PERIOD - 3)


def test_the_last_finished_survey_stays_shown_while_the_next_runs() -> None:
    inventory = TreeInventory()
    run(inventory)
    first = inventory.diagnostics(10.0)["last_run"]["paths_read"]
    inventory.begin(20.0, "t2")
    inventory.next_path(20.0)
    report = inventory.diagnostics(21.0)
    assert report["running"] is True and report["running_paths_read"] == 0
    assert report["last_run"]["paths_read"] == first


def test_unknown_types_and_units_are_reduced_to_other() -> None:
    inventory = TreeInventory()
    tree = {
        CANDIDATES[0]: value(CANDIDATES[0], type="float Value!", unitOfMeasure="x" * 30)
    }
    run(inventory, tree=tree)
    item = entries(inventory)[CANDIDATES[0]]
    assert item["type"] == "other" and item["unit"] == "other"
    assert item["writeable"] is False


@pytest.mark.parametrize(
    ("problem", "status", "code"),
    [
        (IcomProblem.FORBIDDEN, 403, "http_403"),
        (IcomProblem.NOT_FOUND, 404, "http_404"),
        (IcomProblem.HTTP_ERROR, 500, "http_500"),
        (IcomProblem.BUSY, 503, "http_503"),
        (IcomProblem.TIMEOUT, None, "request_timeout"),
        (IcomProblem.EMPTY, 200, "empty_answer"),
    ],
)
def test_result_codes(problem, status, code) -> None:
    assert result_code(IcomError(problem, status)) == code


# ------------------------------------------------------------------ masking


@pytest.mark.parametrize(
    "part",
    [
        "hc1",
        "hs1",
        "dhw1",
        "TB0",
        "tl1",
        "input2",
        "sensors",
        "CHpumpModulation",
        "zn12",
    ],
)
def test_names_with_few_digits_are_no_identifiers(part: str) -> None:
    assert not identifier_like(part)


@pytest.mark.parametrize(
    "part",
    [
        "12345",
        "sn123456789",
        "deadbeef",
        "a1b2c3d4e5f6",
        UUID,
        "00:16:d3:cc:a4:27",
        "0016D3CCA427",
        "192.168.1.20",
        "private-id",
        "Living room",
        "x" * 41,
    ],
)
def test_identifier_like_parts_are_masked(part: str) -> None:
    assert identifier_like(part)
    assert masked_path(f"/heatSources/{part}/x") == "/heatSources/{id}/x"


@pytest.mark.parametrize(
    ("root", "placeholder"),
    [
        ("heatingCircuits", "{hc}"),
        ("dhwCircuits", "{dhw}"),
        ("heatSources", "{hs}"),
        ("solarCircuits", "{solar}"),
        ("swCircuits", "{sw}"),
        ("zones", "{zone}"),
    ],
)
def test_cloud_diagnostics_show_names_and_mask_identifiers(
    root: str, placeholder: str
) -> None:
    named = f"/{root}/sensors/status"
    assert diagnostic_resource_path(named) == named
    for identifier in (SERIAL, UUID, "deadbeef01"):
        path = f"/{root}/{identifier}/status"
        assert diagnostic_resource_path(path) == f"/{root}/{placeholder}/status"
    # The logs keep hiding every unknown child, as before.
    assert "sensors" not in resource_path_template(f"/{root}/sensors/status")
