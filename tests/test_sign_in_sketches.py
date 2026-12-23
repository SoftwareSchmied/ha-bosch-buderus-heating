"""P13.2: the sign-in dialogs show their own sketches and link the guide.

The sketches are files of the integration that Home Assistant delivers
itself; no dialog text in any language refers to an image elsewhere. Both
dialogs (setup and a new sign-in) show the same steps, and the links lead
to existing sections of the setup guide.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from homeassistant.setup import async_setup_component

from custom_components.bosch_buderus_heating import cloud_auth_flow
from custom_components.bosch_buderus_heating.cloud_auth_flow import (
    DOCS_LINKS,
    DOCS_SITE_URL,
    DOCS_SITE_URL_DE,
    GERMAN_LINK_SUFFIX,
    GUIDE_URL,
    SKETCH_DIRECTORY,
    SKETCH_URL,
    async_setup_sign_in_sketches,
    docs_link_placeholders,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.test_config_flow import _start_auth_flow

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

ROOT = Path(__file__).parents[1]
PACKAGE = ROOT / "custom_components" / "bosch_buderus_heating"
FILES = [PACKAGE / "strings.json", *sorted((PACKAGE / "translations").glob("*.json"))]
IMAGE = re.compile(r"!\[[^\]]*\]\(([^)]*)\)")
MARKER = re.compile(r"^<!--\s*site:([\w-]+)\s*-->\s*$", re.MULTILINE)
SKETCHES = (
    "1-open-link.png",
    "2-console-settings.png",
    "3-copy-address.png",
    "4-paste-address.png",
)
PNG = b"\x89PNG\r\n\x1a\n"


def _dialogs(strings: dict) -> list[str]:
    texts = [
        strings["config"]["step"]["auth"].get("description"),
        strings["options"]["step"]["cloud_auth"].get("description"),
    ]
    return [text for text in texts if text is not None]


def _slug(heading: str) -> str:
    """The anchor GitHub gives a heading (github-slugger, as the site build)."""
    text = re.sub(r"<[^>]+>", "", heading.strip())
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.replace("`", "").replace("*", "")
    text = re.sub(r"[^\w\- ]", "", text.lower())
    return text.replace(" ", "-")


def _link(name: str, language: str) -> str:
    """The placeholder of a documentation link in the texts of a language."""
    return name + GERMAN_LINK_SUFFIX if language == "de" else name


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_no_dialog_text_refers_to_an_image_elsewhere(path: Path) -> None:
    strings = json.loads(path.read_text("utf-8"))
    for text in _dialogs(strings):
        assert "<img" not in text.casefold()
        for source in IMAGE.findall(text):
            # A path below the delivered folder, never an address.
            assert source.startswith(SKETCH_URL + "/"), source
            assert "//" not in source and ":" not in source, source
            assert (SKETCH_DIRECTORY / source.removeprefix(SKETCH_URL + "/")).is_file()


@pytest.mark.parametrize("name", ["strings.json", "translations/de.json"])
def test_both_dialogs_show_the_sketches_the_link_and_the_log_step(name: str) -> None:
    strings = json.loads((PACKAGE / name).read_text("utf-8"))
    language = "de" if name.endswith("de.json") else "en"
    setup, again = _dialogs(strings)
    assert setup == again
    assert [source.rsplit("/", 1)[1] for source in IMAGE.findall(setup)] == list(
        SKETCHES
    )
    for placeholder in (
        *(f"{{{_link(link, language)}}}" for link in DOCS_LINKS),
        "{authorization_url}",
        "{redirect_scheme}",
    ):
        assert placeholder in setup
    assert "**Preserve log**" in setup
    assert "**Filter**" in setup
    if name.endswith("de.json"):
        assert "**Protokoll beibehalten**" in setup
    for error in (strings["config"]["error"], strings["options"]["error"]):
        assert "**Failed to launch**" in error["invalid_redirect"]
        assert "**Connecting to**" in error["invalid_redirect"]


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_the_short_chrome_message_leads_to_the_network_method(path: Path) -> None:
    """#195: Chrome may show only the scheme; the dialog names the way out."""
    strings = json.loads(path.read_text("utf-8"))
    network = _link("network_help_url", path.stem)
    for text in _dialogs(strings):
        (step,) = [line for line in text.splitlines() if line.startswith("5. ")]
        # The short message, the link and the steps of the network method.
        assert "`{redirect_scheme}:`" in step, path.name
        assert f"]({{{network}}})" in step, path.name
        for part in ("**Network**", "**Preserve log**", "`callback`", "302"):
            assert part in step, (path.name, part)
        assert "`location`" in step and "Response Headers" in step, path.name
    for error in (strings["config"]["error"], strings["options"]["error"]):
        assert "`{redirect_scheme}:`" in error["invalid_redirect"], path.name
        for key in ("invalid_redirect", "code_without_address", "singlekey_page"):
            assert error[key].endswith(f"]({{{network}}})."), (path.name, key)


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_only_the_german_texts_link_the_german_pages(path: Path) -> None:
    """A German dialog leads to the German page and section; every other
    language to the English one (the placeholder decides, not the server)."""
    text = path.read_text("utf-8")
    for name in DOCS_LINKS:
        german = f"{{{name}{GERMAN_LINK_SUFFIX}}}"
        if path.stem == "de":
            assert f"{{{name}}}" not in text and german in text, name
        else:
            assert german not in text and f"{{{name}}}" in text, (path.name, name)


def test_every_sketch_is_a_small_png_of_the_package() -> None:
    assert sorted(path.name for path in SKETCH_DIRECTORY.iterdir()) == list(SKETCHES)
    for name in SKETCHES:
        content = (SKETCH_DIRECTORY / name).read_bytes()
        assert content.startswith(PNG)
        assert len(content) < 64 * 1024


def _headings(text: str) -> list[str]:
    """The headings of a Markdown text, outside code blocks."""
    headings, fence = [], False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence and (found := re.match(r"#{1,6}\s+(.*)$", line)):
            headings.append(found[1])
    return headings


def _anchors(headings: list[str]) -> set[str]:
    """The anchors of the headings of one page; a repeated one gets a number."""
    seen: dict[str, int] = {}
    anchors = set()
    for heading in headings:
        slug = _slug(heading)
        anchor = slug if slug not in seen else f"{slug}-{seen[slug]}"
        seen[slug] = seen.get(slug, 0) + 1
        anchors.add(anchor)
    return anchors


def _site_pages(docs: Path = ROOT / "docs") -> dict[str, dict[str, set[str]]]:
    """The anchors of each page of the documentation site, per language: the
    headings of the parts of its source files that pages.json names."""
    site = json.loads((ROOT / "website" / "pages.json").read_text("utf-8"))
    assert site["site"] + site["base"] + "/" == DOCS_SITE_URL
    config = (ROOT / "website" / "astro.config.mjs").read_text("utf-8")
    # English is the root locale; German pages are below "de/".
    assert re.search(r"defaultLocale:\s*'root'", config)
    assert re.search(r"\bde:\s*\{[^}]*lang:\s*'de'", config)
    assert f"{DOCS_SITE_URL}de/" == DOCS_SITE_URL_DE
    pages: dict[str, dict[str, set[str]]] = {"en": {}, "de": {}}
    for group in site["groups"]:
        for page in group["pages"]:
            for language, found in pages.items():
                headings: list[str] = []
                for source in page[language]["sources"]:
                    text = (docs / source["file"]).read_text("utf-8")
                    pieces = MARKER.split(text)
                    parts = dict(zip(pieces[1::2], pieces[2::2], strict=True))
                    for part in source.get("parts") or [None]:
                        headings += _headings(text if part is None else parts[part])
                found[page["slug"]] = _anchors(headings)
    return pages


def _check_links(pages: dict[str, dict[str, set[str]]]) -> None:
    for language, index in (("en", 0), ("de", 1)):
        root = DOCS_SITE_URL_DE if language == "de" else DOCS_SITE_URL
        for name, urls in DOCS_LINKS.items():
            page, _, anchor = urls[index].partition("#")
            assert page.startswith(root) and page.endswith("/"), (language, name)
            slug = page.removeprefix(root).rstrip("/")
            assert slug in pages[language], (language, name, slug)
            if anchor:
                assert anchor in pages[language][slug], (language, slug, anchor)


def test_the_links_lead_to_sections_of_the_documentation_site() -> None:
    """Every link of the dialog (English and German) leads to a page of the
    site and to a heading of its source file in the same language."""
    pages = _site_pages()
    assert f"{DOCS_SITE_URL}get-started/sign-in/" == GUIDE_URL
    assert "sign-in-with-singlekey-id" in pages["en"]["get-started/sign-in"]
    assert "mit-singlekey-id-anmelden" in pages["de"]["get-started/sign-in"]
    _check_links(pages)
    assert set(docs_link_placeholders()) == {
        f"{name}{suffix}" for name in DOCS_LINKS for suffix in ("", GERMAN_LINK_SUFFIX)
    }


@pytest.mark.parametrize(
    ("file", "heading"),
    [
        ("setup.md", "### Network method (Firefox and Chrome)"),
        ("setup.de.md", "### Netzwerk-Methode (Firefox und Chrome)"),
        ("setup.de.md", "### Die Anmeldung mit Tablet oder Telefon funktioniert nicht"),
    ],
    ids=["en_network", "de_network", "de_phone"],
)
def test_a_renamed_heading_breaks_the_link_check(tmp_path, file, heading) -> None:
    """The check fails as soon as a linked heading is renamed."""
    docs = ROOT / "docs"
    for source in docs.rglob("*.md"):
        copy = tmp_path / source.relative_to(docs)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_text(source.read_text("utf-8"), "utf-8")
    target = tmp_path / file
    text = target.read_text("utf-8")
    assert heading + "\n" in text
    target.write_text(text.replace(heading + "\n", heading + " (old)\n"), "utf-8")
    with pytest.raises(AssertionError):
        _check_links(_site_pages(tmp_path))


async def test_home_assistant_delivers_the_sketches_without_sign_in(
    hass, hass_client_no_auth, caplog
) -> None:
    assert await async_setup_component(hass, "http", {})
    register = hass.http.async_register_static_paths
    calls: list[object] = []

    async def counted(configs) -> None:
        calls.append(configs)
        await register(configs)

    hass.http.async_register_static_paths = counted
    await async_setup_sign_in_sketches(hass)
    # Once only: a second call (a new setup dialog) registers nothing again.
    await async_setup_sign_in_sketches(hass)
    assert len(calls) == 1
    client = await hass_client_no_auth()
    for name in SKETCHES:
        response = await client.get(f"{SKETCH_URL}/{name}")
        assert response.status == 200
        assert await response.read() == (SKETCH_DIRECTORY / name).read_bytes()
    missing = await client.get(f"{SKETCH_URL}/../manifest.json")
    assert missing.status in (403, 404)
    assert "text steps only" not in caplog.text


async def test_the_integration_start_delivers_the_sketches_and_the_action(
    hass,
) -> None:
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, DOMAIN, {})
    assert hass.data[cloud_auth_flow._SKETCHES_KEY] == SKETCH_URL
    assert hass.services.has_service(DOMAIN, "set_gateway_clock")


async def test_without_the_web_server_nothing_is_registered(hass) -> None:
    await async_setup_sign_in_sketches(hass)
    assert cloud_auth_flow._SKETCHES_KEY not in hass.data


async def test_a_failing_registration_keeps_the_text_steps(hass, caplog) -> None:
    assert await async_setup_component(hass, "http", {})

    async def fail(_configs) -> None:
        raise RuntimeError("route exists")

    hass.http.async_register_static_paths = fail
    await async_setup_sign_in_sketches(hass)
    assert "text steps only" in caplog.text


async def test_a_first_setup_delivers_the_sketches_before_its_dialog(hass) -> None:
    assert await async_setup_component(hass, "http", {})
    result = await _start_auth_flow(hass)
    assert hass.data[cloud_auth_flow._SKETCHES_KEY] == SKETCH_URL
    placeholders = result["description_placeholders"]
    # Both links of each section: the German texts use the "_de" ones.
    for name, (english, german) in DOCS_LINKS.items():
        assert placeholders[name] == english
        assert placeholders[name + GERMAN_LINK_SUFFIX] == german
    assert placeholders["guide_url"] == GUIDE_URL
    assert placeholders["guide_url_de"].startswith(DOCS_SITE_URL_DE)
