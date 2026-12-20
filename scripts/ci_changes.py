"""Tell CI whether a change needs the full test suites (P82).

Reads the changed paths, one per line as ``git diff --name-only`` prints
them, and prints ``code=false`` for $GITHUB_OUTPUT when every path is
documentation, the documentation site, a GitHub form or a test file that only
checks documentation, otherwise ``code=true``. No path at all counts as
code, so an unknown change never skips a suite. The documentation site
(website/, with the README banner below website/banner/) has its own build in
.github/workflows/pages.yml; the tests that read documentation still run.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from fnmatch import fnmatchcase

# "*" also matches "/" here: docs/* covers every file below docs/.
DOCUMENTATION = (
    "docs/*",
    "website/*",
    "*.md",
    ".github/ISSUE_TEMPLATE/*",
    ".github/DISCUSSION_TEMPLATE/*",
    ".github/pull_request_template.md",
)
# Test files that check documentation alone: they import nothing of the
# integration, the scripts or the other tests, no other module imports them,
# and ``pytest --docs-tests`` runs them (tests/test_ci_selection.py checks
# all of this). Every other test file, conftest.py, the helpers, the fixtures
# and this list itself count as code, so a mixed test runs the full suites.
DOCUMENTATION_TESTS = frozenset(
    {
        "tests/test_doc_menu_names.py",
        "tests/test_docs_site.py",
        "tests/test_public_wording_gate.py",
    }
)


def is_documentation(path: str) -> bool:
    return path in DOCUMENTATION_TESTS or any(
        fnmatchcase(path, pattern) for pattern in DOCUMENTATION
    )


def needs_code_checks(paths: Iterable[str]) -> bool:
    changed = [path.strip() for path in paths if path.strip()]
    return not changed or not all(is_documentation(path) for path in changed)


def main() -> None:
    print(f"code={str(needs_code_checks(sys.stdin)).lower()}")


if __name__ == "__main__":
    main()
