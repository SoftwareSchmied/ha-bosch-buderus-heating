"""The release gate runs every check of CI, including the browser tests."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
FRONTEND = ROOT / "tests" / "frontend"


def _jobs(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"]


def _browser_pytest(job: dict) -> set[str]:
    runs = [step["run"] for step in job["steps"] if "pytest" in step.get("run", "")]
    assert len(runs) == 1
    return set(runs[0].split()) - {"pytest", "--no-cov"}


def test_ci_runs_on_every_push_of_a_work_branch() -> None:
    """X88: a push to main or to any work branch starts CI, and it can be
    started by hand; no pattern of an old release round is left."""
    workflow = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
    # PyYAML reads the key "on" as True.
    triggers = workflow[True]
    assert triggers["push"] == {"branches": ["main", "work/**"]}
    assert "pull_request" in triggers
    assert "workflow_dispatch" in triggers


def test_ci_runs_every_home_assistant_browser_test() -> None:
    files = {path.relative_to(ROOT).as_posix() for path in FRONTEND.glob("ha_*.py")}
    assert files >= {
        "tests/frontend/ha_local_first.py",
        "tests/frontend/ha_rescan.py",
    }
    assert _browser_pytest(_jobs("ci.yml")["frontend"]) == files


def test_every_browser_script_has_a_runner() -> None:
    npm = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    run = set(re.findall(r"tests/frontend/([\w.-]+\.cjs)", npm["scripts"]["test"]))
    driven = {
        name
        for path in FRONTEND.glob("ha_*.py")
        for name in re.findall(r'"([\w.-]+\.cjs)"', path.read_text(encoding="utf-8"))
    }
    assert "controls-focus.test.cjs" in run
    assert {path.name for path in FRONTEND.glob("*.cjs")} == run | driven
    assert not run & driven


def test_release_publishes_only_after_the_ci_checks() -> None:
    ci = _jobs("ci.yml")
    release = _jobs("release.yml")
    # The checks run in parallel; publishing waits for every one of them.
    assert release["verify"]["needs"] == ["tag"]
    assert set(release["release"]["needs"]) == {
        "tag",
        "frontend",
        "minimum-version",
        "verify",
    }
    # The compatibility suite (Home Assistant 2026.9.2) runs only in CI.
    assert "compatibility" not in release
    for name in ("frontend", "minimum-version"):
        # The same steps as in CI, so a tag alone cannot skip a CI check.
        assert release[name]["steps"] == ci[name]["steps"], name
        assert release[name]["permissions"] == {"contents": "read"}
    verify = "\n".join(step.get("run", "") for step in release["verify"]["steps"])
    for command in ci["quality"]["steps"][3:]:
        assert command["run"] in verify
    assert any(
        step["run"] == "npm test"
        for step in release["frontend"]["steps"]
        if "run" in step
    )


def test_documented_required_checks_cover_every_ci_job() -> None:
    text = (ROOT / "docs" / "repository-settings.md").read_text(encoding="utf-8")
    line = re.search(r"- Required checks: (.*?)\.\s", text, re.DOTALL)
    assert line is not None
    documented = set(re.findall(r"`([\w-]+)`", line.group(1)))
    assert documented == set(_jobs("ci.yml")) | {"analyze"}
    assert "analyze" in _jobs("codeql.yml")


def test_release_checks_the_tag_before_any_other_job() -> None:
    workflow = yaml.safe_load((WORKFLOWS / "release.yml").read_text(encoding="utf-8"))
    release = workflow["jobs"]
    # Two runs of the same tag never publish at the same time.
    assert workflow["concurrency"] == {
        "group": "release-${{ github.ref }}",
        "cancel-in-progress": False,
    }
    assert "needs" not in release["tag"]
    assert release["tag"]["permissions"] == {"contents": "read"}
    for name in ("frontend", "minimum-version"):
        assert release[name]["needs"] == ["tag"], name
    check = "\n".join(step.get("run", "") for step in release["tag"]["steps"])
    assert "git/ref/tags/${RELEASE_TAG}" in check
    assert "compare/main...${GITHUB_SHA}" in check
    assert "python scripts/release_tag.py" in check
    assert release["tag"]["outputs"] == {
        "prerelease": "${{ steps.check.outputs.prerelease }}"
    }


def test_release_sets_draft_and_pre_release_explicitly() -> None:
    publish = next(
        step
        for step in _jobs("release.yml")["release"]["steps"]
        if step.get("name") == "Publish GitHub release"
    )
    assert publish["env"]["PRERELEASE"] == "${{ needs.tag.outputs.prerelease }}"
    run = publish["run"]
    assert 'release_flags=(--draft=false "--prerelease=${PRERELEASE}")' in run
    assert run.count('"${release_flags[@]}"') == 2
    assert "--verify-tag" in run
    # The type comes only from the checked tag, not from a second rule.
    assert "*-*" not in run


def test_full_suites_run_in_parallel_with_every_gate_kept() -> None:
    ci = _jobs("ci.yml")
    release = _jobs("release.yml")
    suites = [
        (ci["quality"], "pytest -n auto"),
        (ci["compatibility"], "pytest -n auto"),
        (ci["minimum-version"], "pytest -n auto"),
        (release["verify"], "pytest -n auto"),
    ]
    for job, command in suites:
        runs = "\n".join(step.get("run", "") for step in job["steps"])
        assert command in runs.splitlines()
    # Coverage stays a gate: pytest-xdist merges the worker results.
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "--cov-fail-under=95" in config["tool"]["pytest"]["ini_options"]["addopts"]
    assert "pytest-xdist==3.8.0" in config["project"]["optional-dependencies"]["test"]


def test_python_jobs_cache_pip_downloads() -> None:
    for name in ("ci.yml", "release.yml"):
        for job_name, job in _jobs(name).items():
            for step in job["steps"]:
                with_ = step.get("with", {})
                if with_.get("cache") == "pip":
                    assert "pyproject.toml" in with_["cache-dependency-path"], job_name
