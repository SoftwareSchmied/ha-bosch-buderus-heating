"""Mutation scaffold for the refactor mutants (OA-T0; plan 7.3/7.4).

The mutants are data (tests/mutants/*.json), the R packages add theirs.
This format is binding for every data file; both spellings below are allowed:

    {"package": "R2",              # optional: the package of every row
     "mutants": [
       {"id": "M-R2",              # a planned ID or a planned ID + "-<n>"
        "package": "R2",           # per row; may be left out if set above
        "file": "custom_components/bosch_buderus_heating/<module>.py",
        "search": "<exact text, found exactly once>",
        "replace": "<mutated text>",   # may be empty (a deleted line)
        "killers": ["tests/test_<x>.py::test_<y>"],
        "note": "what the mutant breaks"}]}   # or "description"

The package of a row wins over the package of the file. tests/mutants/
refactor.json lists the planned IDs ("planned"); a written mutant carries a
planned ID itself or one with a "-<n>" suffix (M-R1a-1 belongs to M-R1a).

Run it only in a copy without .git (the WSL test copy), never in a worktree:

    python -m tests.helpers.mutation [--only M-R2 ...] [--data FILE ...]

Each mutant is applied, its killer tests run in a separate pytest process
and the file is put back byte for byte. A mutant counts as killed only when
a killer fails on an assertion (AssertionError or pytest.fail, also the
time-out of pytest-timeout and its backstop, tests/helpers/hang_guard.py:
a hang the mutant caused); a crash
(TypeError, an import or collection error) or no test run is reported as
"invalid", because such a mutant proves nothing about the check. A search
text that is missing or found more than once stops the run loudly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

DATA_DIR: Final = Path(__file__).parents[1] / "mutants"
REQUIRED: Final = ("id", "package", "file", "search", "replace", "killers")
# InvariantBroken: a broken invariant of a model check (tests/models/framework.py).
ASSERTION_KINDS: Final = (
    "AssertionError",
    "Failed",
    "RealWaitError",
    "InvariantBroken",
)
KILLED, SURVIVED, INVALID = "killed", "survived", "invalid"
# The first words of the line of tests/helpers/hang_guard.py (not imported:
# the tool runs without pytest's plugins).
BACKSTOP_BANNER: Final = "Timeout backstop:"


class MutationError(RuntimeError):
    """The mutant cannot be applied as written (loud, stops the run)."""


@dataclass(frozen=True, slots=True)
class Mutant:
    id: str
    package: str
    file: str
    search: str
    replace: str
    killers: tuple[str, ...]
    note: str = ""


@dataclass(slots=True)
class Outcome:
    mutant: str
    result: str
    detail: str = ""
    failures: list[str] = field(default_factory=list)


def load(paths: list[Path] | None = None) -> list[Mutant]:
    """Every mutant of the data files; the planned IDs without a pattern are
    not mutants yet."""
    found: list[Mutant] = []
    for path in paths or sorted(DATA_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for item in data.get("mutants", []):
            # The package may stand once for the whole file (see the docstring).
            row = {**item, "package": item.get("package") or data.get("package")}
            # The replacement may be empty (a deleted line); the rest may not.
            missing = [
                name
                for name in REQUIRED
                if not row.get(name) and not (name == "replace" and name in row)
            ]
            if missing:
                raise MutationError(f"{path.name}: {row.get('id')}: missing {missing}")
            found.append(
                Mutant(
                    row["id"],
                    row["package"],
                    row["file"],
                    row["search"],
                    row["replace"],
                    tuple(row["killers"]),
                    row.get("note") or row.get("description", ""),
                )
            )
    ids = [mutant.id for mutant in found]
    doubled = sorted({item for item in ids if ids.count(item) > 1})
    if doubled:
        raise MutationError(f"mutant IDs used twice: {doubled}")
    return found


def planned_id(mutant_id: str, planned: Iterable[str]) -> str | None:
    """The planned ID a written mutant belongs to (itself or its "-<n>" root)."""
    for item in planned:
        if mutant_id == item or mutant_id.startswith(item + "-"):
            return item
    return None


def check_target(root: Path) -> None:
    """Never mutate a worktree or a clone: only a copy without .git."""
    if (root / ".git").exists():
        raise MutationError(
            f"refusing to mutate {root}: it has .git (use the test copy)"
        )


def apply(root: Path, mutant: Mutant) -> bytes:
    """Apply the mutant; return the original bytes."""
    path = root / mutant.file
    if not path.is_file():
        raise MutationError(f"{mutant.id}: {mutant.file} not found")
    original = path.read_bytes()
    text = original.decode("utf-8")
    count = text.count(mutant.search)
    if count != 1:
        raise MutationError(
            f"{mutant.id}: the search text is found {count} times in {mutant.file} "
            "(exactly once needed); update the pattern"
        )
    if mutant.search == mutant.replace:
        raise MutationError(f"{mutant.id}: the replacement changes nothing")
    path.write_bytes(text.replace(mutant.search, mutant.replace).encode("utf-8"))
    return original


def restore(root: Path, mutant: Mutant, original: bytes) -> None:
    path = root / mutant.file
    path.write_bytes(original)
    if hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(original).digest():
        raise MutationError(f"{mutant.id}: {mutant.file} was not restored")


def pytest_command(killers: tuple[str, ...], junit: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-x",
        "-p",
        "no:cacheprovider",
        # respx imports httpx before Home Assistant aliases it (as in pyproject).
        "-p",
        "no:respx",
        "-o",
        "addopts=",
        f"--junitxml={junit}",
        *killers,
    ]


def run_killers(root: Path, mutant: Mutant, timeout: float = 900) -> Outcome:
    with tempfile.TemporaryDirectory() as work:
        junit = Path(work, "junit.xml")
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        try:
            done = subprocess.run(
                pytest_command(mutant.killers, junit),
                cwd=root,
                env=env,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return Outcome(
                mutant.id, INVALID, f"the killers still ran after {timeout:g} s"
            )
        output = (done.stdout or b"") + (done.stderr or b"")
        tail = output.decode(errors="replace")[-2000:]
        if not junit.is_file():
            # The backstop of a hang ends the process before the report is
            # written; its own line names the test (FIX-TH, RV-FIX-TH W2).
            # Only that line counts: at the start of a line of the real
            # stderr, where the backstop writes past pytest's capture (what
            # a killer prints is captured, RV-FIX-TH K11).
            ended = [
                line
                for line in (done.stderr or b"").decode(errors="replace").splitlines()
                if line.startswith(BACKSTOP_BANNER)
            ]
            if ended:
                return Outcome(mutant.id, KILLED, failures=ended[:1])
            return Outcome(
                mutant.id, INVALID, f"no test report (exit {done.returncode})\n{tail}"
            )
        tree = ET.parse(junit)
    cases = list(tree.iter("testcase"))
    errors = [case for case in cases if case.find("error") is not None]
    failures = []
    crashes = []
    for case in cases:
        failure = case.find("failure")
        if failure is None:
            continue
        name = f"{case.get('classname')}::{case.get('name')}"
        message = failure.get("message") or ""
        # The last line of the report names the exception: "file.py:4: AssertionError".
        lines = (failure.text or "").strip().splitlines() or [message]
        kind = lines[-1].rsplit(": ", 1)[-1].strip().rsplit(".", 1)[-1]
        (failures if kind in ASSERTION_KINDS else crashes).append(
            f"{name}: {message[:200]}"
        )
    if failures:
        return Outcome(mutant.id, KILLED, failures=failures)
    if errors or crashes or not cases or done.returncode not in (0, 1):
        detail = "; ".join(crashes) or f"{len(errors)} error(s), exit {done.returncode}"
        return Outcome(mutant.id, INVALID, detail)
    return Outcome(mutant.id, SURVIVED, "every killer passed")


def run(root: Path, mutants: list[Mutant]) -> list[Outcome]:
    check_target(root)
    outcomes = []
    for mutant in mutants:
        original = apply(root, mutant)
        try:
            outcomes.append(run_killers(root, mutant))
        finally:
            restore(root, mutant, original)
    return outcomes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--data", type=Path, action="append")
    parser.add_argument("--only", action="append", default=[])
    args = parser.parse_args(argv)
    mutants = load(args.data)
    if args.only:
        unknown = sorted(set(args.only) - {mutant.id for mutant in mutants})
        if unknown:
            raise MutationError(f"unknown mutants: {unknown}")
        mutants = [mutant for mutant in mutants if mutant.id in args.only]
    outcomes = run(args.root, mutants)
    for outcome in outcomes:
        detail = outcome.detail or (outcome.failures or [""])[0]
        print(f"{outcome.mutant}\t{outcome.result}\t{detail}")
    return 0 if all(outcome.result == KILLED for outcome in outcomes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
