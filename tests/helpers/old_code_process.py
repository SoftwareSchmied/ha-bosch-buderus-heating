"""Old code in a separate process (plan 8.1; OA-M-01/02/05/06, killer M-27).

git archive extracts the whole tree of a tag (code and its own tests) once
into a cache directory; a separate pytest process then runs there:

- capture: one of the tag's own tests creates a case (entry and stored
  files, tests/helpers/upgrade_cases.py) for the upgrade fixtures;
- replay: the old code loads a case that the current code wrote (downgrade)
  and reports whether the entry loads, its warnings, its entity IDs and the
  files after one cycle.

Results are cached per hash of the tag commit, the case and both runner
sources, so only a changed case starts the process again. Without the tag
(a shallow checkout) and without a cache the tests skip;
BBH_REQUIRE_OLD_CODE=1 turns that into a failure (required before every
beta). BBH_OLD_CODE_DIR moves the cache (default ~/.cache/bosch-old-code).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any, Final

import pytest

REPO: Final = Path(__file__).resolve().parents[2]
TAGS: Final = ("v0.9.5", "v0.9.6-beta.1")
CASES_SOURCE: Final = Path(__file__).with_name("upgrade_cases.py")
MARKER: Final = ".owa-tree.json"
PROCESS_TIMEOUT: Final = 900
REPLAY_TEST: Final = '''"""Written by tests/helpers/old_code_process.py."""
import json
import os
from pathlib import Path

import pytest

from tests.owa_upgrade_cases import prepare_storage, replay
from tests.test_local_flow import supported  # noqa: F401  (local replays)

CASES_DIR = Path(os.environ["BBH_CASES_DIR"])
NAMES = sorted(path.stem for path in CASES_DIR.glob("*.json"))


@pytest.fixture
def case(request):
    return json.loads((CASES_DIR / (request.param + ".json")).read_text("utf-8"))


@pytest.fixture
def stored_files(hass_storage, case):
    prepare_storage(hass_storage, case)


# A debounced refresh the old code leaves after its unload is not a downgrade
# failure; Home Assistant's check only warns about it here.
@pytest.mark.parametrize("expected_lingering_timers", [True])
@pytest.mark.parametrize("case", NAMES, indirect=True)
async def test_replay(
    stored_files, hass, enable_custom_integrations, hass_storage, case, request, caplog
):
    result = await replay(hass, hass_storage, case, request, caplog)
    name = request.node.callspec.params["case"]
    Path(os.environ["BBH_RESULTS_DIR"], name + ".json").write_text(
        json.dumps(result, sort_keys=True), encoding="utf-8"
    )
'''


def base_dir() -> Path:
    configured = os.environ.get("BBH_OLD_CODE_DIR")
    return Path(configured) if configured else Path.home() / ".cache" / "bosch-old-code"


def _git(*args: str) -> str | None:
    if not (REPO / ".git").exists() or shutil.which("git") is None:
        return None
    done = subprocess.run(
        ["git", "-C", str(REPO), *args],
        capture_output=True,
        check=False,
        timeout=120,
    )
    return done.stdout.decode() if done.returncode == 0 else None


def tag_tree(tag: str) -> Path | None:
    """The extracted tree of the tag, from the cache or made now; None when
    neither the cache nor the tag is there."""
    if tag not in TAGS:
        raise ValueError(f"unknown tag {tag!r}")
    tree = base_dir() / tag
    if (tree / MARKER).is_file():
        return tree
    commit = _git("rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}")
    if not commit:
        return None
    done = subprocess.run(
        ["git", "-C", str(REPO), "archive", "--format=tar", f"refs/tags/{tag}"],
        capture_output=True,
        check=True,
        timeout=300,
    )
    partial = base_dir() / (tag + ".partial")
    if partial.exists():
        shutil.rmtree(partial)
    partial.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(done.stdout), mode="r:") as archive:
        archive.extractall(partial, filter="data")
    (partial / MARKER).write_text(
        json.dumps({"tag": tag, "commit": commit.strip()}), encoding="utf-8"
    )
    partial.rename(tree)
    return tree


def require_tree(tag: str) -> Path:
    tree = tag_tree(tag)
    if tree is None:
        reason = f"old code {tag} not available (no tag, no {base_dir()})"
        if os.environ.get("BBH_REQUIRE_OLD_CODE") == "1":
            pytest.fail(reason)
        pytest.skip(reason)
    return tree


def commit_of(tree: Path) -> str:
    return json.loads((tree / MARKER).read_text(encoding="utf-8"))["commit"]


def _install(tree: Path) -> None:
    """The shared case module and the replay test; refreshed when changed
    (atomically: parallel test workers share the tree)."""
    for name, content in (
        ("owa_upgrade_cases.py", CASES_SOURCE.read_bytes()),
        ("test_zz_owa_replay.py", REPLAY_TEST.encode()),
    ):
        target = tree / "tests" / name
        if target.is_file() and target.read_bytes() == content:
            continue
        partial = target.with_name(f".{name}.{os.getpid()}")
        partial.write_bytes(content)
        os.replace(partial, target)


def _pytest(
    tree: Path, args: list[str], env: dict[str, str]
) -> subprocess.CompletedProcess:
    _install(tree)
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "--no-cov",
        "-o",
        "addopts=-p no:respx --strict-markers",
        *args,
    ]
    full_env = {**os.environ, "PYTHONPATH": str(tree), **env}
    full_env.pop("BBH_TEST_TIMES", None)
    return subprocess.run(
        command,
        cwd=tree,
        env=full_env,
        capture_output=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
    )


def _failure(what: str, done: subprocess.CompletedProcess) -> AssertionError:
    text = done.stdout.decode(errors="replace")
    log = base_dir() / "last-failure.log"
    log.write_text(text, encoding="utf-8")
    return AssertionError(
        f"{what} failed (exit {done.returncode}, log {log}):\n{text[-3000:]}"
    )


def capture(tag: str, names: list[str]) -> dict[str, dict[str, Any]]:
    """The cases as the tag's own tests create them (upgrade fixtures)."""
    from tests.helpers.upgrade_cases import CASES

    tree = require_tree(tag)
    with tempfile.TemporaryDirectory() as out:
        done = _pytest(
            tree,
            ["-p", "tests.owa_upgrade_cases", *(CASES[name]["test"] for name in names)],
            {"BBH_CAPTURE_OUT": out},
        )
        if done.returncode != 0:
            raise _failure(f"capture with {tag}", done)
        found = {
            path.stem: json.loads(path.read_text("utf-8"))
            for path in Path(out).glob("*.json")
        }
    missing = set(names) - set(found)
    if missing:
        raise AssertionError(f"capture with {tag}: no case for {sorted(missing)}")
    return found


FIXTURES: Final = REPO / "tests" / "fixtures" / "upgrade"


def write_fixtures(tag: str, names: list[str]) -> dict[str, str]:
    """Create the upgrade fixtures of one tag with its own code and tests and
    record them in tests/fixtures/upgrade/MANIFEST.json."""
    cases = capture(tag, names)
    manifest_path = FIXTURES / "MANIFEST.json"
    manifest = (
        json.loads(manifest_path.read_text("utf-8")) if manifest_path.is_file() else {}
    )
    manifest.setdefault(
        "generator", "python -m tests.helpers.old_code_process TAG KIND..."
    )
    manifest.setdefault(
        "note",
        "Synthetic: created by the tag's own tests (tests/helpers/upgrade_cases.py"
        " CASES); entry and stored files after that test.",
    )
    tags = manifest.setdefault("tags", {})
    entry = tags.setdefault(tag, {"commit": commit_of(require_tree(tag)), "cases": {}})
    entry["commit"] = commit_of(require_tree(tag))
    written: dict[str, str] = {}
    for name, case in sorted(cases.items()):
        text = json.dumps(case, sort_keys=True, separators=(",", ":")) + "\n"
        path = FIXTURES / tag / (name + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        written[name] = hashlib.sha256(text.encode()).hexdigest()
        entry["cases"][name] = {"test": _case_test(name), "sha256": written[name]}
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return written


def _case_test(name: str) -> str:
    from tests.helpers.upgrade_cases import CASES

    return CASES[name]["test"]


def load_fixture(tag: str, name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / tag / (name + ".json")).read_text("utf-8"))


# Values that differ from run to run without changing what the old code
# loads stay out of the cache key: wall-clock times of the run, the random
# registry IDs of newly made entities and devices, the sign-in history.
_VOLATILE_FILES: Final = (".auth_history.",)
_VOLATILE_FIELDS: Final = frozenset(
    {
        "at",
        "created_at",
        "first_seen_at",
        "modified_at",
        "age_s",
        "access_token_remaining_s",
        "seconds_since_previous_event",
        "id",
        "device_id",
        "fingerprint",
        "key",
    }
)


def _without_volatile(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _without_volatile(item)
            for key, item in value.items()
            if key not in _VOLATILE_FIELDS
        }
    if isinstance(value, list):
        return [_without_volatile(item) for item in value]
    return value


def _stable(case: dict[str, Any]) -> dict[str, Any]:
    storage = {
        key: _without_volatile(value)
        for key, value in case.get("storage", {}).items()
        if not any(part in key for part in _VOLATILE_FILES)
    }
    return {**case, "storage": storage}


def _key(tree: Path, case: dict[str, Any]) -> str:
    digest = hashlib.sha256()
    for part in (
        commit_of(tree).encode(),
        CASES_SOURCE.read_bytes(),
        REPLAY_TEST.encode(),
        json.dumps(_stable(case), sort_keys=True).encode(),
    ):
        digest.update(hashlib.sha256(part).digest())
    return digest.hexdigest()


def replay(tag: str, cases: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The old code loads each case once; cached per hash."""
    tree = require_tree(tag)
    cache = base_dir() / "results"
    cache.mkdir(parents=True, exist_ok=True)
    keys = {name: _key(tree, case) for name, case in cases.items()}
    results: dict[str, dict[str, Any]] = {}
    for name, key in keys.items():
        hit = cache / (key + ".json")
        if hit.is_file():
            results[name] = json.loads(hit.read_text("utf-8"))
    todo = {name: case for name, case in cases.items() if name not in results}
    if todo:
        with tempfile.TemporaryDirectory() as work:
            cases_dir, results_dir = Path(work, "cases"), Path(work, "results")
            cases_dir.mkdir()
            results_dir.mkdir()
            for name, case in todo.items():
                (cases_dir / (name + ".json")).write_text(json.dumps(case), "utf-8")
            done = _pytest(
                tree,
                ["tests/test_zz_owa_replay.py"],
                {"BBH_CASES_DIR": str(cases_dir), "BBH_RESULTS_DIR": str(results_dir)},
            )
            if done.returncode != 0:
                raise _failure(f"replay with {tag}", done)
            for name in todo:
                text = (results_dir / (name + ".json")).read_text("utf-8")
                (cache / (keys[name] + ".json")).write_text(text, "utf-8")
                results[name] = json.loads(text)
    return results


if __name__ == "__main__":
    from tests.helpers.upgrade_cases import CASES

    _tag, *_names = sys.argv[1:]
    for _name, _digest in write_fixtures(_tag, _names or sorted(CASES)).items():
        print(_tag, _name, _digest[:12])
