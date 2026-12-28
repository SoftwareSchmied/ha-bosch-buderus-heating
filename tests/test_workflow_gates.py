"""The release gate runs every check of CI, including the browser tests."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
FRONTEND = ROOT / "tests" / "frontend"
SHARDS = [1, 2, 3, 4]
# P82: the parts of each required check in CI.
PARTS = {
    "quality-static": "quality",
    "quality-tests": "quality",
    "quality-coverage": "quality",
    "quality-docs": "quality",
    "quality-old-code": "quality",
    "frontend-tests": "frontend",
    "compatibility-tests": "compatibility",
    "minimum-version-tests": "minimum-version",
}
# Release jobs with exactly the steps of a CI job.
RELEASE_JOBS_FROM_CI = {
    "frontend": "frontend-tests",
    "minimum-version": "minimum-version-tests",
    "compatibility": "compatibility-tests",
    "verify-tests": "quality-tests",
    "coverage": "quality-coverage",
}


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


def test_the_old_code_job_runs_the_downgrade_and_the_legacy_copy() -> None:
    """OA-T1d-S14 (RV-OA-11a round 2, OA-M-05/06): the job with the release
    tags runs the downgrade into the released code as well as the legacy
    copy; the other test jobs check out without tags and skip them."""
    (run,) = [
        step["run"]
        for step in _jobs("ci.yml")["quality-old-code"]["steps"]
        if "pytest" in step.get("run", "")
    ]
    files = set(run.split())
    assert {
        "tests/test_open_web_api_legacy.py",
        "tests/test_open_web_api_downgrade.py",
    } <= files, run


def test_ci_runs_every_home_assistant_browser_test() -> None:
    files = {path.relative_to(ROOT).as_posix() for path in FRONTEND.glob("ha_*.py")}
    assert files >= {
        "tests/frontend/ha_local_first.py",
        "tests/frontend/ha_rescan.py",
    }
    assert _browser_pytest(_jobs("ci.yml")["frontend-tests"]) == files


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
        "compatibility",
        "verify",
        "verify-tests",
        "coverage",
    }
    # The same steps as in CI, so a tag alone cannot skip a CI check. P82:
    # both older Home Assistant versions, as docs/repository-settings.md says.
    for name, ci_name in RELEASE_JOBS_FROM_CI.items():
        assert release[name]["steps"] == ci[ci_name]["steps"], name
        assert release[name].get("strategy") == ci[ci_name].get("strategy"), name
        assert release[name]["permissions"] == {"contents": "read"}
    verify = "\n".join(step.get("run", "") for step in release["verify"]["steps"])
    for command in ci["quality-static"]["steps"][3:]:
        assert command["run"] in verify
    assert any(
        step["run"] == "npm test"
        for step in release["frontend"]["steps"]
        if "run" in step
    )


def test_documented_required_checks_cover_every_ci_job() -> None:
    """The documented checks are the CI jobs of these names; every other CI
    job is the change check or a part (named after its check) that the job
    of the check waits for."""
    documented = _required_checks()
    ci = _jobs("ci.yml")
    assert documented == set(ci) - set(PARTS) - {"changes"} | {"analyze"}
    assert "analyze" in _jobs("codeql.yml")
    for part, check in PARTS.items():
        assert part.startswith(f"{check}-"), part
        assert part in ci[check]["needs"], part


def _required_checks() -> set[str]:
    text = (ROOT / "docs" / "repository-settings.md").read_text(encoding="utf-8")
    line = re.search(r"- Required checks: (.*?)\.\s", text, re.DOTALL)
    assert line is not None
    return set(re.findall(r"`([\w-]+)`", line.group(1)))


def test_no_required_check_is_skipped_by_a_job_condition() -> None:
    """RV5: GitHub does not evaluate the name of a skipped job, so a required
    check whose job a condition skips never reports and the pull request
    waits for it (a pull request of documentation alone, for example). The
    job of every required check runs always: without a condition, or with
    always() and a step that judges the parts."""
    jobs = {**_jobs("ci.yml"), **_jobs("codeql.yml")}
    checks = _required_checks()
    assert {"frontend", "quality", "compatibility", "analyze"} <= checks
    for check in checks:
        assert jobs[check].get("if", "always()") == "always()", check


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
    for name in ("frontend", "minimum-version", "compatibility", "verify-tests"):
        assert release[name]["needs"] == ["tag"], name
    assert release["coverage"]["needs"] == ["verify-tests"]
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
    """P82: every full suite runs in four parts side by side, each part with
    pytest-xdist, and together they cover every test file once
    (tests/test_ci_selection.py)."""
    ci = _jobs("ci.yml")
    release = _jobs("release.yml")
    suites = [
        ci["quality-tests"],
        ci["compatibility-tests"],
        ci["minimum-version-tests"],
        release["verify-tests"],
        release["compatibility"],
        release["minimum-version"],
    ]
    for job in suites:
        assert job["strategy"] == {"fail-fast": False, "matrix": {"shard": SHARDS}}
        step = next(
            step for step in job["steps"] if step.get("run", "").startswith("pytest ")
        )
        assert step["env"] == {"SHARD": "${{ matrix.shard }}"}
        assert re.search(
            rf'^pytest -n auto (--no-cov )?--shard "\$\{{SHARD\}}/{len(SHARDS)}"',
            step["run"],
            re.MULTILINE,
        ), step["run"]
    # Coverage stays a gate: each part keeps its data, one job combines them
    # and applies the threshold of pyproject.toml to the whole.
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert config["tool"]["coverage"]["report"]["fail_under"] == 95
    addopts = config["tool"]["pytest"]["ini_options"]["addopts"]
    assert "--cov=custom_components/bosch_buderus_heating" in addopts
    assert "--cov-fail-under" not in addopts
    test = config["project"]["optional-dependencies"]["test"]
    assert "pytest-xdist==3.8.0" in test
    assert any(name.startswith("coverage==") for name in test)
    parts = "\n".join(step.get("run", "") for step in ci["quality-tests"]["steps"])
    assert "--cov-fail-under=0" in parts
    combine = "\n".join(step.get("run", "") for step in ci["quality-coverage"]["steps"])
    assert f"-eq {len(SHARDS)}" in combine
    assert "python -m coverage combine" in combine
    assert "python -m coverage report" in combine
    assert "--fail-under" not in combine


def test_each_required_check_judges_its_parts() -> None:
    """P82: the job of a required check runs always and fails unless the
    change check passed and every part it needs passed, or the change does
    not need them. A push to a work branch gives the checks it leaves to the
    pull request another name, so no skip stands in for a required check."""
    ci = _jobs("ci.yml")
    for check in sorted(set(PARTS.values())):
        job = ci[check]
        assert job["if"] == "always()", check
        assert job["needs"][0] == "changes", check
        step = job["steps"][0]
        assert step["env"]["CHANGES"] == "${{ needs.changes.result }}"
        results = {
            value.removeprefix("${{ needs.").removesuffix(".result }}")
            for value in step["env"].values()
            if value.endswith(".result }}")
        }
        assert results == set(job["needs"]), check
        assert "exit 1" in step["run"]
    for check in ("frontend", "compatibility", "minimum-version"):
        assert ci[check]["name"] == (
            "${{ (github.event_name == 'push' && github.ref != 'refs/heads/main')"
            f" && '{check} (pull requests only)' || '{check}' }}}}"
        )
    assert "name" not in ci["quality"]
    for check in ("dependency-audit", "hassfest", "hacs"):
        assert "needs" not in ci[check] and "if" not in ci[check], check


def test_documentation_changes_skip_only_through_job_conditions() -> None:
    """P82: no path filter on the workflow itself, which would leave the
    required checks waiting; the change check decides per job."""
    workflow = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
    for trigger in workflow[True].values():
        assert not {"paths", "paths-ignore"} & set(trigger or {})
    run = "\n".join(
        step.get("run", "") for step in workflow["jobs"]["changes"]["steps"]
    )
    assert "python3 scripts/ci_changes.py" in run
    docs = workflow["jobs"]["quality-docs"]
    assert docs["if"] == "needs.changes.outputs.code == 'false'"
    assert any("--docs-tests" in step.get("run", "") for step in docs["steps"])
    # Test files can be documentation too: formatting and lint run for them.
    runs = [step.get("run", "") for step in docs["steps"]]
    assert "ruff format --check ." in runs
    assert "ruff check ." in runs


def test_only_the_change_check_may_read_the_runs_of_ci() -> None:
    """P97: the change check asks GitHub for the last passed run of this
    branch; it alone may read the runs, and it may not write."""
    workflow = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    assert jobs["changes"]["permissions"] == {"contents": "read", "actions": "read"}
    assert [name for name, job in jobs.items() if "permissions" in job] == ["changes"]
    step = next(step for step in jobs["changes"]["steps"] if step.get("id") == "scope")
    assert step["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert "github.event.before" not in (WORKFLOWS / "ci.yml").read_text(
        encoding="utf-8"
    )


def test_python_jobs_cache_pip_downloads() -> None:
    for name in ("ci.yml", "release.yml"):
        for job_name, job in _jobs(name).items():
            for step in job["steps"]:
                with_ = step.get("with", {})
                if with_.get("cache") == "pip":
                    assert "pyproject.toml" in with_["cache-dependency-path"], job_name


class _Repository:
    """A git repository on which the change check of CI runs as on GitHub."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.requests = path.parent / "gh-requests"
        self.tokens = path.parent / "gh-tokens"
        (path / "scripts").mkdir(parents=True)
        shutil.copy(ROOT / "scripts" / "ci_changes.py", path / "scripts")
        self.git("init", "-q", "-b", "main")
        self.commit({"custom_components/x/helper.py": "VALUE = 1\n"})

    def git(self, *args: str) -> str:
        return subprocess.run(
            [
                "git",
                "-c",
                "user.name=ci",
                "-c",
                "user.email=ci@example.invalid",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            cwd=self.path,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def commit(self, files: dict[str, str]) -> str:
        for name, content in files.items():
            (self.path / name).parent.mkdir(parents=True, exist_ok=True)
            (self.path / name).write_text(content, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def move(self, old: str, new: str) -> str:
        (self.path / new).parent.mkdir(parents=True, exist_ok=True)
        self.git("mv", old, new)
        self.git("commit", "-q", "-m", "move")
        return self.git("rev-parse", "HEAD")

    def scope(self, event: str, ref: str, passed: str | None = None) -> dict[str, str]:
        """Run the step; GitHub names ``passed`` as the commit of the last
        passed run of this branch, and None stands for a failed request."""
        step = next(
            step
            for step in _jobs("ci.yml")["changes"]["steps"]
            if step.get("id") == "scope"
        )
        output = self.path.parent / "github-output"
        output.write_text("", encoding="utf-8")
        # gh, the GitHub CLI of the runners, answers as GitHub would.
        tools = self.path.parent / "bin"
        tools.mkdir(exist_ok=True)
        self.requests.write_text("", encoding="utf-8")
        self.tokens.write_text("", encoding="utf-8")
        answer = "exit 1" if passed is None else f"printf '%s\\n' '{passed}'"
        gh = tools / "gh"
        gh.write_text(
            f'#!/bin/bash\nprintf \'%s\\n\' "$*" >> "{self.requests}"\n'
            f'printf \'%s\\n\' "${{GH_TOKEN:-none}}" >> "{self.tokens}"\n{answer}\n',
            encoding="utf-8",
        )
        gh.chmod(0o755)
        environment = {
            **os.environ,
            "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
            "EVENT": event,
            "REF": ref,
            "BRANCH": ref.removeprefix("refs/heads/"),
            "REPOSITORY": "owner/repository",
            "GH_TOKEN": "token",
            "GITHUB_OUTPUT": str(output),
        }
        # The shell of a run step on GitHub's Linux runners.
        subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
            cwd=self.path,
            env=environment,
            check=True,
            capture_output=True,
        )
        lines = output.read_text(encoding="utf-8").splitlines()
        return dict(line.split("=", 1) for line in lines)


@pytest.fixture
def repository(tmp_path: Path) -> _Repository:
    if os.name == "nt" or not all(map(shutil.which, ("bash", "git", "python3"))):
        pytest.skip("runs the step as on GitHub's Linux runners")
    return _Repository(tmp_path / "repository")


def test_the_change_check_skips_the_suites_for_documentation_alone(
    repository: _Repository,
) -> None:
    passed = repository.git("rev-parse", "HEAD")
    repository.commit({"docs/setup.md": "text\n"})
    work = repository.scope("push", "refs/heads/work/docs", passed)
    assert work == {"full": "false", "code": "false"}
    passed = repository.git("rev-parse", "HEAD")
    repository.commit({"custom_components/x/helper.py": "VALUE = 2\n"})
    assert repository.scope("push", "refs/heads/work/code", passed)["code"] == "true"


def test_a_test_of_documentation_alone_skips_the_suites(
    repository: _Repository,
) -> None:
    passed = repository.git("rev-parse", "HEAD")
    repository.commit({"tests/test_docs_site.py": "VALUE = 1\n"})
    assert repository.scope("push", "refs/heads/work/docs", passed)["code"] == "false"
    passed = repository.git("rev-parse", "HEAD")
    repository.commit({"tests/test_release.py": "VALUE = 1\n"})
    assert repository.scope("push", "refs/heads/work/docs", passed)["code"] == "true"


def test_a_file_moved_into_the_documentation_runs_the_suites(
    repository: _Repository,
) -> None:
    """RV5: git diff shows a moved file only with its new path; a module or
    a test fixture moved below docs/ is still a change of the code."""
    passed = repository.git("rev-parse", "HEAD")
    repository.move("custom_components/x/helper.py", "docs/helper.py")
    assert repository.scope("push", "refs/heads/work/move", passed)["code"] == "true"


def test_a_push_to_main_always_runs_the_suites(repository: _Repository) -> None:
    """RV5: a newer push cancels the run of the one before; on main a push
    of documentation alone must not leave the code of that one untested."""
    passed = repository.git("rev-parse", "HEAD")
    repository.commit({"README.md": "text\n"})
    assert repository.scope("push", "refs/heads/main", passed) == {
        "full": "true",
        "code": "true",
    }


def test_a_work_branch_compares_with_its_last_passed_run(
    repository: _Repository,
) -> None:
    """P97: a newer push cancels the run of the one before, and a run can
    fail. A push of documentation alone after such a run compares with the
    last commit whose run passed, so the code of the run before is tested."""
    passed = repository.git("rev-parse", "HEAD")
    cancelled = repository.commit({"custom_components/x/helper.py": "VALUE = 2\n"})
    repository.commit({"CHANGELOG.md": "text\n"})
    assert repository.scope("push", "refs/heads/work/beta", passed) == {
        "full": "false",
        "code": "true",
    }
    # GitHub is asked for the last passed push run of CI on this branch.
    assert repository.requests.read_text(encoding="utf-8").split() == [
        "api",
        "--method",
        "GET",
        "repos/owner/repository/actions/workflows/ci.yml/runs",
        "-f",
        "branch=work/beta",
        "-f",
        "event=push",
        "-f",
        "status=success",
        "-f",
        "per_page=1",
        "--jq",
        ".workflow_runs[0].head_sha",
    ]
    # Once the run of that code has passed, documentation alone skips again.
    assert repository.scope("push", "refs/heads/work/beta", cancelled) == {
        "full": "false",
        "code": "false",
    }


@pytest.mark.parametrize(
    "answer",
    [
        None,  # the request failed
        "",  # no run of this branch has passed
        "null",
        "not a commit",
        "0" * 40,  # a commit this checkout does not have
        "side",  # a commit that is not part of this branch
        "HEAD^1",
    ],
)
def test_a_work_branch_without_a_known_passed_run_runs_the_suites(
    repository: _Repository, answer: str | None
) -> None:
    """P97: when GitHub names no passed run, or a commit this branch does
    not contain, everything runs."""
    repository.git("checkout", "-q", "-b", "side")
    side = repository.commit({"docs/side.md": "text\n"})
    repository.git("checkout", "-q", "main")
    repository.commit({"docs/main.md": "text\n"})
    passed = side if answer == "side" else answer
    assert repository.scope("push", "refs/heads/work/beta", passed) == {
        "full": "false",
        "code": "true",
    }


def test_a_manual_run_on_a_work_branch_runs_everything(
    repository: _Repository,
) -> None:
    passed = repository.git("rev-parse", "HEAD")
    repository.commit({"docs/setup.md": "text\n"})
    assert repository.scope("workflow_dispatch", "refs/heads/work/beta", passed) == {
        "full": "true",
        "code": "true",
    }
    assert repository.requests.read_text(encoding="utf-8") == ""


def test_a_pull_request_compares_with_its_target(repository: _Repository) -> None:
    """The checkout of a pull request is the merge commit; its first parent
    is the target branch, so the request needs no run of GitHub."""
    repository.git("checkout", "-q", "-b", "work/docs")
    repository.commit({"docs/setup.md": "text\n"})
    repository.git("checkout", "-q", "main")
    repository.git("merge", "-q", "--no-ff", "-m", "merge", "work/docs")
    assert repository.scope("pull_request", "refs/pull/1/merge") == {
        "full": "true",
        "code": "false",
    }
    assert repository.requests.read_text(encoding="utf-8") == ""


def _token_probe(repository: _Repository) -> Path:
    """The change script, replaced by one that notes whether it sees a token."""
    seen = repository.path.parent / "token-seen"
    (repository.path / "scripts" / "ci_changes.py").write_text(
        "import os, pathlib\n"
        f"pathlib.Path({str(seen)!r}).write_text("
        "os.environ.get('GH_TOKEN', 'none'), encoding='utf-8')\n"
        "print('code=false')\n",
        encoding="utf-8",
    )
    return seen


def test_the_key_reaches_only_the_request_to_github(
    repository: _Repository,
) -> None:
    """ST094: the change script runs code of the branch or of a pull request;
    only the request of a push to a work branch gets the token."""
    seen = _token_probe(repository)
    passed = repository.git("rev-parse", "HEAD")
    repository.commit({"docs/setup.md": "text\n"})
    assert repository.scope("push", "refs/heads/work/docs", passed)["code"] == "false"
    assert repository.tokens.read_text(encoding="utf-8") == "token\n"
    assert seen.read_text(encoding="utf-8") == "none"
    seen.unlink()
    repository.git("checkout", "-q", "-b", "work/more")
    repository.commit({"docs/other.md": "text\n"})
    repository.git("checkout", "-q", "main")
    repository.git("merge", "-q", "--no-ff", "-m", "merge", "work/more")
    assert repository.scope("pull_request", "refs/pull/1/merge")["code"] == "false"
    assert repository.tokens.read_text(encoding="utf-8") == ""
    assert seen.read_text(encoding="utf-8") == "none"


def test_the_test_environment_pins_the_bluetooth_stack_of_home_assistant() -> None:
    """The Bluetooth fixture of the Home Assistant test plugin (autouse, for
    every test) patches parts of habluetooth that a newer release no longer
    has (habluetooth 10, 2026-12-20): an environment that resolves the
    newest habluetooth ends every test in an error. The test environment of
    the current Home Assistant takes Home Assistant's own pins of its
    Bluetooth stack through the bluetooth extra of pytest-homeassistant."""
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    test = config["project"]["optional-dependencies"]["test"]
    plugin = [name for name in test if name.startswith("pytest-homeassistant")]
    assert len(plugin) == 1
    assert re.fullmatch(
        r"pytest-homeassistant\[bluetooth\]==\d{4}\.\d+\.\d+", plugin[0]
    )
    assert not any(name.startswith("habluetooth") for name in test)
    # CI, the browser tests and the release install exactly this environment.
    for workflow, job in (
        ("ci.yml", "quality-tests"),
        ("ci.yml", "frontend-tests"),
        ("release.yml", "verify-tests"),
        ("release.yml", "frontend"),
    ):
        runs = "\n".join(step.get("run", "") for step in _jobs(workflow)[job]["steps"])
        assert 'python -m pip install -e ".[test]"' in runs, (workflow, job)


# The Bluetooth stack that homeassistant/package_constraints.txt pins for the
# release of each pytest-homeassistant-custom-component version a job installs.
# Raise an entry together with the version in the workflows.
CUSTOM_COMPONENT_BLUETOOTH = {
    "0.13.365": ("2026.9.2", "6.26.11", "1.6.4"),
    "0.13.333": ("2026.5.4", "6.1.0", "1.5.3"),
}
OLDER_HOME_ASSISTANT_JOBS = [
    ("ci.yml", "compatibility-tests"),
    ("ci.yml", "minimum-version-tests"),
    ("release.yml", "compatibility"),
    ("release.yml", "minimum-version"),
]


def test_only_the_known_jobs_install_an_older_home_assistant() -> None:
    """A new job with pytest-homeassistant-custom-component falls under the
    check of its Bluetooth pins."""
    found = [
        (path.name, job_name)
        for path in sorted(WORKFLOWS.glob("*.yml"))
        for job_name, job in _jobs(path.name).items()
        if any(
            "pytest-homeassistant-custom-component" in step.get("run", "")
            for step in job.get("steps", [])
        )
    ]
    assert sorted(found) == sorted(OLDER_HOME_ASSISTANT_JOBS)


@pytest.mark.parametrize(("workflow", "job"), OLDER_HOME_ASSISTANT_JOBS)
def test_older_home_assistant_jobs_pin_their_bluetooth_stack(
    workflow: str, job: str
) -> None:
    """pytest-homeassistant-custom-component has no bluetooth extra: the jobs
    on older Home Assistant releases pin habluetooth and
    bluetooth-auto-recovery themselves, to the versions of the release they
    install; without them every test ends in an error."""
    steps = _jobs(workflow)[job]["steps"]
    installs = [
        step
        for step in steps
        if "pytest-homeassistant-custom-component==" in step.get("run", "")
    ]
    assert len(installs) == 1, (workflow, job)
    words = installs[0]["run"].split()
    # One plain command: in a folded block "#" is no YAML comment but cuts the
    # rest of the command off in the shell.
    assert not any(
        word.startswith("#") or word in {";", "&&", "||", "|"} for word in words
    ), (workflow, job)
    plugin = [
        word.split("==", 1)[1]
        for word in words
        if word.startswith("pytest-homeassistant-custom-component==")
    ]
    assert len(plugin) == 1, (workflow, job)
    assert plugin[0] in CUSTOM_COMPONENT_BLUETOOTH, (workflow, job, plugin[0])
    release, habluetooth, recovery = CUSTOM_COMPONENT_BLUETOOTH[plugin[0]]
    assert f"Home Assistant {release} " in installs[0]["name"], (workflow, job)
    bluetooth = sorted(
        word
        for word in words
        if word.startswith(("habluetooth", "bluetooth-auto-recovery"))
    )
    assert bluetooth == [
        f"bluetooth-auto-recovery=={recovery}",
        f"habluetooth=={habluetooth}",
    ], (workflow, job)
    # No other step installs another version.
    for step in steps:
        if step is not installs[0]:
            run = step.get("run", "")
            assert "habluetooth" not in run, (workflow, job, step.get("name"))
            assert "bluetooth-auto-recovery" not in run, (workflow, job)
