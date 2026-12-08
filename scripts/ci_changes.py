"""Tell CI whether a change needs the full test suites (P82).

Reads the changed paths, one per line as ``git diff --name-only`` prints
them, and prints ``code=false`` for $GITHUB_OUTPUT when every path is
documentation, the documentation site or a GitHub form, otherwise
``code=true``. No path at all counts as code, so an unknown change never
skips a suite. The documentation site (website/) has its own build in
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


def is_documentation(path: str) -> bool:
    return any(fnmatchcase(path, pattern) for pattern in DOCUMENTATION)


def needs_code_checks(paths: Iterable[str]) -> bool:
    changed = [path.strip() for path in paths if path.strip()]
    return not changed or not all(is_documentation(path) for path in changed)


def main() -> None:
    print(f"code={str(needs_code_checks(sys.stdin)).lower()}")


if __name__ == "__main__":
    main()
