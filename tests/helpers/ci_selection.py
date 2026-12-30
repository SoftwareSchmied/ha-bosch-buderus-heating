"""Choose the test files of a CI job (P82).

``pytest --shard 2/4`` runs the second of four parts that CI runs side by
side. Each test file belongs to exactly one part; the parts are balanced by
the run time of each file stored in ``tests/shard_durations.json`` (a file
without an entry counts with the median). The split depends only on that
file and on the test files, so every job and every xdist worker computes the
same parts.
``pytest --shard-store-durations`` writes the run times of a full run back.

``pytest --docs-tests`` runs only the test files that read documentation
(files below ``docs/``, a Markdown file, README or CHANGELOG), directly or
through a helper or script they import. CI runs them alone when a change
touches nothing but documentation and forms.
"""

from __future__ import annotations

import ast
import fnmatch
import json
import re
import statistics
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path

import pytest

DURATIONS = Path(__file__).resolve().parent.parent / "shard_durations.json"
_SHARD = re.compile(r"(\d+)/(\d+)")
# A text that names a documentation file: a path below docs/, a Markdown
# file, the README or the CHANGELOG (web addresses do not count).
_DOCS = re.compile(r"(^|/)docs(/|$)|\.md$|readme|changelog", re.IGNORECASE)


def parse_shard(value: str) -> tuple[int, int]:
    """Return (part, count) of a value such as ``2/4``."""
    match = _SHARD.fullmatch(value.strip())
    if match is None:
        raise pytest.UsageError(f"--shard expects PART/COUNT, such as 1/4: {value}")
    part, count = int(match[1]), int(match[2])
    if not 1 <= part <= count:
        raise pytest.UsageError(f"--shard part must be between 1 and {count}: {value}")
    return part, count


def find_test_files(tests_dir: Path, patterns: Iterable[str]) -> list[str]:
    """All test files below tests_dir, as paths relative to its parent."""
    patterns = list(patterns)
    root = tests_dir.parent
    return sorted(
        path.relative_to(root).as_posix()
        for path in tests_dir.rglob("*.py")
        if any(fnmatch.fnmatch(path.name, pattern) for pattern in patterns)
        and "__pycache__" not in path.parts
    )


def load_durations(path: Path | None = None) -> dict[str, float]:
    path = path or DURATIONS
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {str(name): float(seconds) for name, seconds in data.items()}


def split(
    files: Iterable[str], durations: Mapping[str, float], count: int
) -> list[list[str]]:
    """Distribute the files over count parts of about equal run time.

    The longest file goes first into the part with the least time so far
    (ties: the lower part number); files without a stored time count with
    the median of the stored times of these files.
    """
    files = sorted(set(files))
    known = [durations[name] for name in files if name in durations]
    default = statistics.median(known) if known else 1.0

    def weight(name: str) -> float:
        return durations.get(name, default)

    loads = [0.0] * count
    parts: list[list[str]] = [[] for _ in range(count)]
    for name in sorted(files, key=lambda name: (-weight(name), name)):
        index = min(range(count), key=lambda part: (loads[part], part))
        parts[index].append(name)
        loads[index] += weight(name)
    return [sorted(part) for part in parts]


def _names_file(item: ast.AST) -> bool:
    """A string constant that names a documentation file (no web address)."""
    return (
        isinstance(item, ast.Constant)
        and isinstance(item.value, str)
        and "://" not in item.value
        and any(_DOCS.search(word) for word in item.value.split())
    )


def _names_documentation(node: ast.AST) -> bool:
    """A string in the code (a docstring too) that names a documentation file."""
    return any(_names_file(item) for item in ast.walk(node))


def names_documentation(path: Path) -> bool:
    return _names_documentation(ast.parse(path.read_bytes()))


def _module(name: str) -> str:
    return name.replace(".", "/") + ".py"


class _Module:
    """The top-level names of a module below tests/ or scripts/, and what it
    imports from the others: local name -> (module, name or None for the
    module itself)."""

    def __init__(self, tree: ast.Module, known: Collection[str]) -> None:
        self.defined: dict[str, ast.stmt] = {}
        self.imported: dict[str, tuple[str, str | None]] = {}
        for statement in tree.body:
            if isinstance(statement, ast.ImportFrom) and statement.level == 0:
                for alias in statement.names:
                    local = alias.asname or alias.name
                    whole = _module(f"{statement.module}.{alias.name}")
                    if whole in known:
                        self.imported[local] = (whole, None)
                    elif _module(str(statement.module)) in known:
                        self.imported[local] = (
                            _module(str(statement.module)),
                            alias.name,
                        )
            elif isinstance(statement, ast.Import):
                for alias in statement.names:
                    if alias.asname and _module(alias.name) in known:
                        self.imported[alias.asname] = (_module(alias.name), None)
            elif isinstance(
                statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
            ):
                self.defined[statement.name] = statement
            elif isinstance(statement, ast.Assign | ast.AnnAssign):
                targets = (
                    statement.targets
                    if isinstance(statement, ast.Assign)
                    else [statement.target]
                )
                for target in targets:
                    for item in ast.walk(target):
                        if isinstance(item, ast.Name):
                            self.defined[item.id] = statement


def _scan(
    node: ast.AST, module: _Module, own: str
) -> tuple[bool, set[tuple[str, str]]]:
    """One walk through a top-level statement: whether a string in it names a
    documentation file (_names_file), and the names it uses as
    (module, name): one of its own module ``own``, an imported one, or an
    attribute of an imported module."""
    names = False
    found: set[tuple[str, str]] = set()
    for item in ast.walk(node):
        if isinstance(item, ast.Constant):
            names = names or _names_file(item)
        elif isinstance(item, ast.Name):
            module_name, name = module.imported.get(item.id, (own, item.id))
            if name is not None:
                found.add((module_name, name))
        elif isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name):
            source = module.imported.get(item.value.id)
            if source is not None and source[1] is None:
                found.add((source[0], item.attr))
    return names, found


def documentation_tests(root: Path, files: Iterable[str]) -> set[str]:
    """The test files that read documentation: a string in the file names a
    documentation file, or a test uses a function, class or value of a
    helper, a script or another test file that does (through any number of
    them). Each file is parsed and each of its statements walked once."""
    paths = {
        path.relative_to(root).as_posix(): path
        for folder in ("tests", "scripts")
        for path in (root / folder).rglob("*.py")
        if "__pycache__" not in path.parts
    }
    trees = {name: ast.parse(path.read_bytes()) for name, path in paths.items()}
    modules = {name: _Module(tree, paths.keys()) for name, tree in trees.items()}
    named: set[str] = set()
    # Per module, its top-level names that read documentation, and what the
    # others use.
    reading: dict[str, set[str]] = {}
    uses: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for name, tree in trees.items():
        module = modules[name]
        scanned = {
            id(statement): _scan(statement, module, name) for statement in tree.body
        }
        if any(names for names, _ in scanned.values()):
            named.add(name)
        reading[name] = set()
        for local, statement in module.defined.items():
            names, used = scanned[id(statement)]
            if names:
                reading[name].add(local)
            else:
                uses[name, local] = used
    changed = True
    while changed:
        changed = False
        for (name, local), used in uses.items():
            if local not in reading[name] and any(
                item in reading.get(source, ()) for source, item in used
            ):
                reading[name].add(local)
                changed = True
    return {
        name for name in files if name in modules and (name in named or reading[name])
    }


class _Selection:
    """Leave out the test files of other jobs, before they are imported."""

    def __init__(
        self, root: Path, files: Iterable[str], selected: Iterable[str], header: str
    ) -> None:
        self.root = root
        self.files = frozenset(files)
        self.selected = frozenset(selected)
        self.header = header

    def pytest_report_header(self) -> str:
        return f"{self.header}: {len(self.selected)} of {len(self.files)} test files"

    def _other(self, path: Path) -> bool:
        """A test file of another job."""
        if path.suffix != ".py":
            return False
        try:
            name = path.relative_to(self.root).as_posix()
        except ValueError:
            return False
        return name in self.files and name not in self.selected

    def pytest_ignore_collect(self, collection_path: Path) -> bool | None:
        return True if self._other(collection_path) else None

    def pytest_collection_modifyitems(
        self, config: pytest.Config, items: list[pytest.Item]
    ) -> None:
        """A test file named on the command line is collected even so (pytest
        asks the hook above only while it walks a directory): its tests are
        deselected here."""
        other = [item for item in items if self._other(item.path)]
        if other:
            config.hook.pytest_deselected(items=other)
            items[:] = [item for item in items if not self._other(item.path)]


class DurationStore:
    """Sum the run time of each test file and write it at the end of the run."""

    def __init__(self) -> None:
        self.seconds: defaultdict[str, float] = defaultdict(float)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self.seconds[report.nodeid.split("::", 1)[0]] += report.duration

    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        if hasattr(session.config, "workerinput") or not self.seconds:
            return
        stored = load_durations()
        stored.update({name: round(sec, 2) for name, sec in self.seconds.items()})
        root = session.config.rootpath
        current = {
            name: seconds for name, seconds in stored.items() if (root / name).exists()
        }
        DURATIONS.write_text(
            json.dumps(dict(sorted(current.items())), indent=1) + "\n",
            encoding="utf-8",
        )


def addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("ci-selection", "choose the test files of a CI job")
    group.addoption(
        "--shard",
        metavar="PART/COUNT",
        help="run only this part of the test files, such as 2/4",
    )
    group.addoption(
        "--docs-tests",
        action="store_true",
        help="run only the test files that read documentation",
    )
    group.addoption(
        "--shard-store-durations",
        action="store_true",
        help=f"write the run time of each test file to {DURATIONS.name}",
    )


def configure(config: pytest.Config) -> None:
    shard = config.getoption("--shard")
    docs = config.getoption("--docs-tests")
    if shard or docs:
        root = config.rootpath
        files = find_test_files(root / "tests", config.getini("python_files"))
        selected = set(files)
        headers = []
        if shard:
            part, count = parse_shard(shard)
            selected &= set(split(files, load_durations(), count)[part - 1])
            headers.append(f"shard {part}/{count}")
        if docs:
            selected &= documentation_tests(root, files)
            headers.append("documentation tests")
        plugin = _Selection(root, files, selected, ", ".join(headers))
        config.pluginmanager.register(plugin, "ci-selection")
    if config.getoption("--shard-store-durations"):
        config.pluginmanager.register(DurationStore(), "shard-durations")
