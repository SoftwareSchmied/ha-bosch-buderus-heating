"""The documentation site (website/) and its pages from docs/.

Every page of the site exists in English and in German, comes from files in
docs/ (or marked parts of them) and is listed in website/pages.json. The
workflow that builds and deploys the site, the README and the manifest point
to the same address.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
DOCS = ROOT / "docs"
WEBSITE = ROOT / "website"
PAGES = json.loads((WEBSITE / "pages.json").read_text(encoding="utf-8"))
SITE = "https://softwareschmied.github.io/ha-bosch-buderus-heating/"
MARKER = re.compile(r"^<!--\s*site:([\w-]+)\s*-->\s*$", re.MULTILINE)
ENTRIES = [
    (page["slug"], language, page[language])
    for group in PAGES["groups"]
    for page in group["pages"]
    for language in ("en", "de")
    if language in page
]


def _sources(language: str) -> set[tuple[str, str | None]]:
    return {
        (source["file"], part)
        for _, lang, entry in ENTRIES
        if lang == language
        for source in entry["sources"]
        for part in source.get("parts", [None])
    }


def _text(file: str, part: str | None) -> str:
    """The text of a source: the whole file or one marked part."""
    text = (DOCS / file).read_text(encoding="utf-8")
    if part is None:
        return text
    pieces = MARKER.split(text)
    # [before, name, text, name, text, ...]
    named = dict(zip(pieces[1::2], pieces[2::2], strict=True))
    return named[part]


def test_the_site_address_is_the_same_everywhere() -> None:
    assert PAGES["site"] + PAGES["base"] + "/" == SITE
    manifest = json.loads(
        (ROOT / "custom_components/bosch_buderus_heating/manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["documentation"] == SITE
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f'<a href="{SITE}"><b>Documentation</b></a>' in readme
    assert f"{SITE}de/" in readme


def test_every_page_has_an_english_and_a_german_version() -> None:
    """F5: the whole user documentation in both languages."""
    slugs = [page["slug"] for group in PAGES["groups"] for page in group["pages"]]
    assert len(slugs) == len(set(slugs))
    assert len(slugs) >= 60
    for group in PAGES["groups"]:
        assert group["label"]["en"] and group["label"]["de"]
        for page in group["pages"]:
            for language in ("en", "de"):
                entry = page[language]
                assert entry["title"].strip(), (page["slug"], language)
                assert 50 <= len(entry["description"]) <= 200, (page["slug"], language)
                assert entry["sources"], (page["slug"], language)
    landing = WEBSITE / "src" / "landing"
    assert {path.name for path in landing.glob("*.mdx")} == {"en.mdx", "de.mdx"}


@pytest.mark.parametrize(("slug", "language", "entry"), ENTRIES)
def test_the_sources_of_a_page_exist(slug: str, language: str, entry: dict) -> None:
    for source in entry["sources"]:
        path = DOCS / source["file"]
        assert path.is_file(), (slug, language, source["file"])
        markers = MARKER.findall(path.read_text(encoding="utf-8"))
        for part in source.get("parts", []):
            assert markers.count(part) == 1, (slug, language, source["file"], part)
        if "parts" not in source:
            assert not markers, (slug, language, source["file"])


def test_the_german_pages_have_their_own_sources() -> None:
    """A German page never shows the English text, and German text that
    exists stays on the site."""
    english = _sources("en")
    german = _sources("de")
    assert not english & german
    for file, _ in german:
        assert file.endswith(".de.md") or file in {name for name, _ in english}
    on_site = {file for file, _ in english | german}
    translations = {
        path.relative_to(DOCS).as_posix() for path in DOCS.rglob("*.de.md")
    }
    assert translations <= on_site


@pytest.mark.parametrize(
    ("file", "part"), sorted(_sources("de"), key=lambda item: (item[0], item[1] or ""))
)
def test_a_german_source_is_german(file: str, part: str | None) -> None:
    words = _text(file, part).lower().split()
    assert words.count("und") > words.count("and"), (file, part)
    assert words.count("die") + words.count("der") > words.count("the"), (file, part)


@pytest.mark.parametrize(
    ("file", "part"), sorted(_sources("en"), key=lambda item: (item[0], item[1] or ""))
)
def test_an_english_source_is_english(file: str, part: str | None) -> None:
    words = _text(file, part).lower().split()
    assert words.count("and") > words.count("und"), (file, part)


def test_every_marked_part_is_on_a_page() -> None:
    used = _sources("en") | _sources("de")
    for path in DOCS.rglob("*.md"):
        name = path.relative_to(DOCS).as_posix()
        for part in MARKER.findall(path.read_text(encoding="utf-8")):
            if part != "end":
                assert (name, part) in used, (name, part)


def test_the_site_workflow_builds_every_documentation_change() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/pages.yml").read_text(encoding="utf-8")
    )
    triggers = workflow[True]
    for event in ("push", "pull_request"):
        assert {"docs/**", "website/**"} <= set(triggers[event]["paths"])
    assert triggers["push"]["branches"] == ["main"]
    assert workflow["permissions"] == {"contents": "read"}
    build, deploy = workflow["jobs"]["build"], workflow["jobs"]["deploy"]
    assert build["permissions"] == {"contents": "read", "pages": "read"}
    assert deploy["permissions"] == {"pages": "write", "id-token": "write"}
    # The deployment waits until GitHub Pages deploys from this workflow.
    assert deploy["if"] == "needs.build.outputs.deploy == 'true'"
    runs = "\n".join(step.get("run", "") for step in build["steps"])
    assert "npm ci" in runs and "npm run build" in runs
    assert "/pages" in runs and "workflow" in runs
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"]), step


def test_the_site_build_checks_its_links() -> None:
    config = (WEBSITE / "astro.config.mjs").read_text(encoding="utf-8")
    assert "starlightLinksValidator(" in config
    package = json.loads((WEBSITE / "package.json").read_text(encoding="utf-8"))
    assert package["scripts"]["build"].startswith("node scripts/sync-docs.mjs && ")
    assert (WEBSITE / "package-lock.json").is_file()
    ignored = (WEBSITE / ".gitignore").read_text(encoding="utf-8").split()
    assert {"dist/", "node_modules/", "src/content/docs/"} <= set(ignored)


def test_the_readme_highlights_match_the_banner() -> None:
    """The banner shows the six highlights; the README repeats them as text
    for readers and search engines."""
    highlights = json.loads(
        (WEBSITE / "banner" / "highlights.json").read_text(encoding="utf-8")
    )
    assert len(highlights) == 6
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for item in highlights:
        assert f"- **{item['title']}** – {item['text']}" in readme
        for variant in ("", "-dark"):
            icon = DOCS / "assets" / "icons" / f"{item['icon']}{variant}.svg"
            assert icon.read_text(encoding="utf-8").startswith("<svg")
    for theme in ("light", "dark"):
        banner = DOCS / "images" / f"banner-{theme}.png"
        assert banner.read_bytes().startswith(b"\x89PNG")
        assert banner.stat().st_size < 700_000
        assert f"docs/images/banner-{theme}.png" in readme
    assert 'media="(prefers-color-scheme: dark)"' in readme
