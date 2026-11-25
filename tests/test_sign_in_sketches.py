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
    GUIDE_URL,
    PHONE_HELP_URL,
    SKETCH_DIRECTORY,
    SKETCH_URL,
    async_setup_sign_in_sketches,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.test_config_flow import _start_auth_flow

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

ROOT = Path(__file__).parents[1]
PACKAGE = ROOT / "custom_components" / "bosch_buderus_heating"
FILES = [PACKAGE / "strings.json", *sorted((PACKAGE / "translations").glob("*.json"))]
IMAGE = re.compile(r"!\[[^\]]*\]\(([^)]*)\)")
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
    """The anchor GitHub gives a heading."""
    text = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return text.replace(" ", "-")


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
    setup, again = _dialogs(strings)
    assert setup == again
    assert [source.rsplit("/", 1)[1] for source in IMAGE.findall(setup)] == list(
        SKETCHES
    )
    for placeholder in (
        "{guide_url}",
        "{phone_help_url}",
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


def test_every_sketch_is_a_small_png_of_the_package() -> None:
    assert sorted(path.name for path in SKETCH_DIRECTORY.iterdir()) == list(SKETCHES)
    for name in SKETCHES:
        content = (SKETCH_DIRECTORY / name).read_bytes()
        assert content.startswith(PNG)
        assert len(content) < 64 * 1024


def test_the_links_lead_to_sections_of_the_setup_guide() -> None:
    headings = {
        _slug(line.lstrip("#"))
        for line in (ROOT / "docs" / "setup.md").read_text("utf-8").splitlines()
        if line.startswith("#")
    }
    for url in (GUIDE_URL, PHONE_HELP_URL):
        page, anchor = url.split("#")
        assert page.endswith("/docs/setup.md")
        assert anchor in headings, anchor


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
    assert placeholders["guide_url"] == GUIDE_URL
    assert placeholders["phone_help_url"] == PHONE_HELP_URL
