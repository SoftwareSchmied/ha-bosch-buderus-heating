"""Compare the published API specifications with the pin (weekly, read-only).

Run by .github/workflows/spec-watch.yml after it has downloaded the published
files of bosch-home-comfort/api-docs (branch main) into a directory::

    python -m scripts.spec_watch DOWNLOADED_DIR REPORT.md [--commit SHA]

For every pinned profile the SHA-256 of the published file is compared with
scripts/api_spec/PIN.json. A difference is assessed with
scripts/compare_local_api_spec.py and written to REPORT.md, the body of the
issue the workflow opens; a file that is not YAML is reported as not
readable, one the comparison fails on as not comparable. The last line on
standard output is
``changed=true`` or ``changed=false`` (a step output). Nothing in the
repository changes: moving the pin stays a reviewed step
(scripts/update_local_api_catalog.py, release checklist in docs/release.md).
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # also when started as a file
    sys.path.insert(0, str(ROOT))

TITLE = "Published API specification differs from the pin"
# GitHub limits an issue body to 65536 characters.
BODY_LIMIT = 60000


def report(directory: Path, commit: str | None = None) -> tuple[list[str], str]:
    """The profiles whose published file differs and the report text."""
    import yaml

    from scripts.compare_local_api_spec import render, run
    from scripts.update_local_api_catalog import pin

    pinned = pin()
    changed: list[str] = []
    sections: list[str] = []
    for profile, facts in pinned["profiles"].items():
        name = Path(facts["source_file"]).name
        path = directory / name
        if not path.is_file():
            changed.append(profile)
            missing = facts["source_file"]
            sections.append(f"## {profile}\n\n{missing} is not published.\n")
            continue
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() == facts["sha256"]:
            continue
        changed.append(profile)
        try:
            spec = yaml.safe_load(raw)
        except yaml.YAMLError as error:
            mark = getattr(error, "problem_mark", None)
            where = "" if mark is None else f" (YAML error in line {mark.line + 1})"
            sections.append(f"## {profile}\n\n{name} is not readable{where}.\n")
            continue
        if not isinstance(spec, dict):
            sections.append(f"## {profile}\n\n{name} is not an OpenAPI document.\n")
            continue
        try:
            changes, header = run(spec, raw, profile)
        except Exception as error:  # the issue names the comparison failure
            sections.append(
                f"## {profile}\n\n{name} could not be compared "
                f"({type(error).__name__}).\n"
            )
            continue
        sections.append(render(changes, header))
    lines = [
        f"The weekly comparison found a published specification that differs "
        f"from the pin (commit {pinned['commit']}, tag {pinned['tag']}).",
        "",
    ]
    if commit:
        lines += [f"Published state: bosch-home-comfort/api-docs@{commit}", ""]
    lines += [
        "Before the pin moves: review the changes below with "
        "``python -m scripts.compare_local_api_spec``, then update "
        "scripts/api_spec/ and run ``python scripts/update_local_api_catalog.py`` "
        "(release checklist in docs/release.md).",
        "",
    ]
    text = "\n".join(lines) + "\n".join(sections)
    if len(text) > BODY_LIMIT:
        text = text[:BODY_LIMIT] + "\n\n(cut; the full report is in the run's files)\n"
    return changed, text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("directory", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--commit")
    args = parser.parse_args(argv)
    changed, text = report(args.directory, args.commit)
    if changed:
        args.report.write_text(text, encoding="utf-8")
        print("Differs from the pin:", ", ".join(changed))
    else:
        print("The published specifications are the pinned ones.")
    print(f"changed={'true' if changed else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
