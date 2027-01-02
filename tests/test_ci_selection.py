"""P82: the choice of test files for the parallel CI jobs.

Each full suite runs in four parts; together they must run every test file
exactly once. A change of documentation alone runs the tests that read it.
"""

from __future__ import annotations

import ast
import json
import statistics
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.ci_changes import DOCUMENTATION_TESTS, is_documentation, needs_code_checks
from tests.helpers import ci_selection
from tests.helpers.ci_selection import (
    documentation_tests,
    find_test_files,
    load_durations,
    names_documentation,
    parse_shard,
    split,
)

ROOT = Path(__file__).parents[1]
FILES = find_test_files(ROOT / "tests", ["test_*.py"])


@pytest.mark.parametrize("count", [1, 2, 4, 7])
def test_the_parts_run_every_test_file_exactly_once(count: int) -> None:
    parts = split(FILES, load_durations(), count)
    assert len(parts) == count
    assert all(parts)
    assert sorted(name for part in parts for name in part) == FILES
    assert len(FILES) > 600
    assert "tests/test_ci_selection.py" in FILES
    assert not any("/helpers/" in name or "/frontend/" in name for name in FILES)


def test_the_parts_do_not_depend_on_the_order_or_the_machine() -> None:
    durations = load_durations()
    first = split(FILES, durations, 4)
    assert split(list(reversed(FILES)), dict(reversed(durations.items())), 4) == first
    # Each xdist worker and each CI job computes the same parts.
    assert split(FILES, durations, 4) == first


def test_the_parts_take_about_the_same_time() -> None:
    durations = load_durations()
    assert set(durations) & set(FILES), "tests/shard_durations.json is empty"
    parts = split(FILES, durations, 4)
    known = [durations[name] for name in FILES if name in durations]
    default = statistics.median(known)
    loads = [sum(durations.get(name, default) for name in part) for part in parts]
    assert max(loads) - min(loads) <= max(known)


def test_a_file_without_a_stored_time_counts_with_the_median() -> None:
    durations = {"a": 10.0, "b": 1.0, "c": 3.0}
    # "new" weighs 3, the median: a (10) against c, new and b (3 + 3 + 1).
    assert split(["a", "b", "c", "new"], durations, 2) == [["a"], ["b", "c", "new"]]
    assert split(["x", "y", "z"], {}, 2) == [["x", "z"], ["y"]]


@pytest.mark.parametrize(
    ("value", "expected"), [("1/4", (1, 4)), (" 4/4 ", (4, 4)), ("1/1", (1, 1))]
)
def test_shard_values(value: str, expected: tuple[int, int]) -> None:
    assert parse_shard(value) == expected


@pytest.mark.parametrize("value", ["0/4", "5/4", "1", "a/4", "1/4/2", "-1/4", ""])
def test_wrong_shard_values_stop_the_run(value: str) -> None:
    with pytest.raises(pytest.UsageError):
        parse_shard(value)


def test_a_part_leaves_out_only_the_test_files_of_other_parts() -> None:
    files = ["tests/test_a.py", "tests/test_b.py"]
    selection = ci_selection._Selection(ROOT, files, ["tests/test_a.py"], "x")
    assert selection.pytest_ignore_collect(ROOT / "tests/test_a.py") is None
    assert selection.pytest_ignore_collect(ROOT / "tests/test_b.py") is True
    # Directories, helpers, the browser tests and other files stay untouched.
    for path in ("tests", "tests/helpers/x.py", "tests/frontend/ha_x.py", "a.txt"):
        assert selection.pytest_ignore_collect(ROOT / path) is None
    assert selection.pytest_ignore_collect(Path("/elsewhere/test_b.py")) is None
    assert selection.pytest_report_header() == "x: 1 of 2 test files"
    # A test file named on the command line: its tests are deselected.
    deselected: list[object] = []
    config = SimpleNamespace(
        hook=SimpleNamespace(pytest_deselected=lambda items: deselected.extend(items))
    )
    items = [
        SimpleNamespace(path=ROOT / name)
        for name in ("tests/test_a.py", "tests/test_b.py", "tests/helpers/x.py")
    ]
    kept = list(items)
    selection.pytest_collection_modifyitems(config, kept)
    assert kept == [items[0], items[2]]
    assert deselected == [items[1]]


def test_the_run_times_of_a_run_are_stored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored = tmp_path / "durations.json"
    stored.write_text(
        json.dumps({"tests/test_ci_selection.py": 9.0, "tests/test_gone.py": 1.0})
    )
    monkeypatch.setattr(ci_selection, "DURATIONS", stored)
    store = ci_selection.DurationStore()
    for nodeid, duration in (
        ("tests/test_ci_selection.py::test_a", 0.5),
        ("tests/test_ci_selection.py::test_b[1]", 0.25),
        ("tests/test_workflow_gates.py::test_c", 2.0),
    ):
        store.pytest_runtest_logreport(
            SimpleNamespace(nodeid=nodeid, duration=duration)
        )
    worker = SimpleNamespace(config=SimpleNamespace(workerinput={}, rootpath=ROOT))
    store.pytest_sessionfinish(worker)
    assert json.loads(stored.read_text())["tests/test_gone.py"] == 1.0
    store.pytest_sessionfinish(SimpleNamespace(config=SimpleNamespace(rootpath=ROOT)))
    # Files that no longer exist drop out; the rest is sorted by name.
    assert json.loads(stored.read_text()) == {
        "tests/test_ci_selection.py": 0.75,
        "tests/test_workflow_gates.py": 2.0,
    }


@pytest.fixture(scope="module")
def repository_docs() -> set[str]:
    """The documentation tests of the repository, worked out once per module."""
    return documentation_tests(ROOT, FILES)


def test_the_documentation_tests_include_every_reader_of_documentation(
    repository_docs: set[str],
) -> None:
    docs = repository_docs
    assert {
        "tests/test_doc_menu_names.py",
        "tests/test_public_wording_gate.py",
        "tests/test_release.py",
        "tests/test_workflow_gates.py",
        # Through tests/helpers/heat_generator_contract.py (docs/schemas).
        "tests/test_heat_generator_contract.py",
    } <= docs
    assert "tests/test_icom_crypto.py" not in docs
    assert len(docs) < len(FILES) // 5


def test_the_documentation_tests_follow_what_a_test_uses(tmp_path: Path) -> None:
    """A test reads documentation through the functions it uses, over
    scripts, helpers and other test files; importing a module that has such a
    function is not enough."""
    files = {
        "scripts/notes.py": 'CHANGELOG = "CHANGELOG.md"\n'
        "def notes():\n    return open(CHANGELOG).read()\n"
        "def other():\n    return 1\n",
        "tests/helpers/shared.py": "from scripts.notes import notes\n"
        "def wrapped():\n    return notes()\n"
        "def plain():\n    return 2\n",
        "tests/test_a.py": "from tests.helpers.shared import wrapped\n"
        "def test_a():\n    wrapped()\n",
        "tests/test_b.py": "from tests.helpers.shared import plain\n"
        "def test_b():\n    plain()\n",
        "tests/test_c.py": "from tests import test_a as a\n"
        "def test_c():\n    a.test_a()\n",
        "tests/test_d.py": "import scripts.notes as notes\n"
        "def test_d():\n    notes.other()\n",
        "tests/test_e.py": "import scripts.notes as notes\n"
        "def test_e():\n    notes.notes()\n",
    }
    for name, source in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(source, encoding="utf-8")
    tests = find_test_files(tmp_path / "tests", ["test_*.py"])
    assert documentation_tests(tmp_path, tests) == {
        "tests/test_a.py",
        "tests/test_c.py",
        "tests/test_e.py",
    }


def test_documentation_is_found_by_name(tmp_path: Path) -> None:
    def names(source: str) -> bool:
        path = tmp_path / "test_x.py"
        path.write_text(source, encoding="utf-8")
        return names_documentation(path)

    assert names('ROOT / "docs" / "setup.md"')
    assert names('Path("README.md")')
    assert names('open("CHANGELOG.md")')
    assert names('f"docs/{name}.json"')
    assert not names('hashlib.md5(b"docs?")')
    assert not names('"https://example.org/docs/k-40.md"')
    assert not names('"documentation"')


@pytest.mark.parametrize(
    "paths",
    [
        ["docs/setup.md"],
        ["README.md", "docs/images/card.png", "CHANGELOG.md"],
        [".github/ISSUE_TEMPLATE/bug.yml", ".github/DISCUSSION_TEMPLATE/ideas.yml"],
        [".github/pull_request_template.md", "custom_components/x/README.md"],
        # The documentation site builds in its own workflow (pages.yml).
        ["website/pages.json", "website/package-lock.json", "docs/faq.de.md"],
        ["website/scripts/sync-docs.mjs", "website/src/landing/en.mdx"],
        ["README.md"],
        # The README banner: its render script, highlights, pages and images.
        [
            "website/banner/render-banner.mjs",
            "website/banner/highlights.json",
            "website/banner/banner.html",
            "docs/images/banner-dark.png",
        ],
        # Test files that check documentation alone run with --docs-tests.
        ["tests/test_docs_site.py"],
        ["README.md", "tests/test_docs_site.py", "website/banner/gallery.html"],
        ["tests/test_doc_menu_names.py", "tests/test_public_wording_gate.py"],
    ],
)
def test_documentation_alone_skips_the_full_suites(paths: list[str]) -> None:
    assert all(is_documentation(path) for path in paths)
    assert not needs_code_checks(path + "\n" for path in paths)


@pytest.mark.parametrize(
    "paths",
    [
        [],
        ["", "  "],
        ["docs/setup.md", "custom_components/bosch_buderus_heating/sensor.py"],
        ["tests/test_ci_selection.py"],
        ["README.md", "custom_components/bosch_buderus_heating/manifest.json"],
        ["tests/test_docs_site.py", "custom_components/x/sensor.py"],
        # A test that also checks code or the release scripts is code.
        ["README.md", "tests/test_release.py"],
        ["tests/test_docs_site.py", "tests/test_release.py"],
        ["tests/test_workflow_gates.py"],
        ["tests/conftest.py"],
        ["tests/helpers/ci_selection.py"],
        ["tests/shard_durations.json"],
        ["tests/fixtures/x.json"],
        ["tests/test_docs_site_extra.py"],
        ["scripts/ci_changes.py"],
        ["README.md", ".github/workflows/ci.yml"],
        [".github/workflows/ci.yml"],
        ["pyproject.toml"],
        [".github/dependabot.yml"],
        [".github/workflows/pages.yml"],
        ["website.py"],
        ["docs.py"],
        ["readme.txt"],
    ],
)
def test_any_other_change_runs_the_full_suites(paths: list[str]) -> None:
    assert needs_code_checks(paths)


# T3: calls that import a module or run a file by name (``importlib``,
# ``__import__``, ``runpy``, ``pytest.importorskip``).
_IMPORTING_CALLS = frozenset(
    {"__import__", "import_module", "importorskip", "run_module", "reload"}
)
_FILE_CALLS = frozenset(
    {"run_path", "spec_from_file_location", "SourceFileLoader", "load_source"}
)
# A module or file named by something other than a text written out.
DYNAMIC = "<dynamic>"


def _called(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    return func.id if isinstance(func, ast.Name) else ""


def _imports(path: Path) -> set[str]:
    """The modules a file imports, ``from . import x`` as ``.x``; also
    those imported through a call with the name written out, a file run by a
    call as ``<file>``, and any other name as ``DYNAMIC``."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_bytes())):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            found.add(module)
            found.update(f"{module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Call) and (
            (name := _called(node)) in _IMPORTING_CALLS | _FILE_CALLS
        ):
            first = node.args[0] if node.args else None
            if name == "reload" or not (
                isinstance(first, ast.Constant) and isinstance(first.value, str)
            ):
                found.add(DYNAMIC)
            elif name in _FILE_CALLS:
                found.add("<file>")
            else:
                found.add(first.value)
    return found


def test_imports_through_a_call_count_as_imports(tmp_path: Path) -> None:
    """T3: a documentation test may not reach code through importlib either."""
    source = tmp_path / "probe.py"
    source.write_text(
        "import importlib, runpy\n"
        "from importlib import import_module\n"
        "importlib.import_module('custom_components.bosch_buderus_heating')\n"
        "import_module('scripts.ci_changes')\n"
        "__import__('tests.helpers')\n"
        "pytest.importorskip('homeassistant')\n"
        "importlib.import_module(name)\n"
        "runpy.run_path('scripts/ci_changes.py')\n"
        "json.loads('{}')\n",
        encoding="utf-8",
    )
    assert _imports(source) == {
        "importlib",
        "runpy",
        "importlib.import_module",
        "custom_components.bosch_buderus_heating",
        "scripts.ci_changes",
        "tests.helpers",
        "homeassistant",
        DYNAMIC,
        "<file>",
    }


def test_listed_documentation_tests_check_documentation_alone(
    repository_docs: set[str],
) -> None:
    """A change of one of these test files runs only the documentation tests:
    each must run there, use no code of the integration, the scripts or the
    other tests, and no other module may use it."""
    assert DOCUMENTATION_TESTS, "the list of documentation tests is empty"
    docs = repository_docs
    # The documentation tests check this list, also after a change of docs.
    assert "tests/test_ci_selection.py" in docs
    assert set(DOCUMENTATION_TESTS) <= set(FILES)
    assert set(DOCUMENTATION_TESTS) <= docs
    local = {"custom_components", "homeassistant", "scripts", "tests", ""}
    local |= {DYNAMIC, "<file>"}
    for name in sorted(DOCUMENTATION_TESTS):
        imported = {module.split(".")[0] for module in _imports(ROOT / name)}
        assert not imported & local, name
    names = {name.removesuffix(".py").replace("/", ".") for name in DOCUMENTATION_TESTS}
    stems = {Path(name).stem for name in DOCUMENTATION_TESTS}
    for path in sorted(
        [*(ROOT / "tests").rglob("*.py"), *(ROOT / "scripts").rglob("*.py")]
    ):
        if "__pycache__" in path.parts:
            continue
        used = {
            module
            for module in _imports(path)
            if module in names
            or module.split(".")[-1] in stems
            or any(module.startswith(f"{name}.") for name in names)
        }
        assert not used, path.relative_to(ROOT).as_posix()
