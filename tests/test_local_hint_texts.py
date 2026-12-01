"""The hints for the local gateway setup and the token dialogs are in every language."""

import json
from pathlib import Path

import pytest

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
FILES = [PACKAGE / "strings.json", *sorted((PACKAGE / "translations").glob("*.json"))]


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_the_unlock_error_names_the_way_out_for_another_network(path):
    data = _load(path)
    title = data["config"]["step"]["local_token"]["title"]
    for part in ("config", "options"):
        # The second cause of the 412 answer and the existing token as the way out.
        assert title in data[part]["error"]["local_unlock_required"], (path, part)


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_the_token_dialogs_do_not_promise_the_revocation_of_older_tokens(path):
    steps = _load(path)["options"]["step"]
    for step in ("local_tokens", "local_tokens_remove"):
        text = steps[step]["description"]
        # Older tokens are no longer described as usually remaining; the
        # sentence that replaces it and the one about the token in use stay.
        assert text.count("{confirmed}") == 1 and text.endswith("{note}"), (path, step)
    english = _load(PACKAGE / "strings.json")["options"]["step"]
    assert (
        "cannot be revoked from Home Assistant"
        in english["local_tokens"]["description"]
    )
    assert "usually remain" not in english["local_tokens"]["description"]
    assert (
        "cannot be revoked from Home Assistant"
        in english["local_tokens_remove"]["description"]
    )


def test_the_icom_password_hint_names_who_sets_the_private_password():
    options = _load(PACKAGE / "strings.json")["options"]
    for text in (
        options["error"]["icom_invalid_auth"],
        options["step"]["connection_test_auth_icom"]["description"],
        options["step"]["icom_access"]["description"],
        options["step"]["icom_access"]["data_description"]["private_password"],
    ):
        # The personal password is set when the gateway is paired in the app
        # or in the old device app; no text claims the app never sets it.
        assert text.count("when pairing") == 1, text
        assert "old device app" in text
        assert "never sets" not in text and "never saved" not in text


def test_the_icom_password_hints_name_both_ways_to_set_it():
    # X141 (without a stored private password) and P65 (wrong private
    # password): the old device app that connects only locally first, since
    # pairing in the cloud app does not always set it on the gateway (#157).
    # No text claims that this integration sets the password or that the
    # gateway has to be removed from an app.
    options = _load(PACKAGE / "strings.json")["options"]
    for text in (
        options["error"]["icom_invalid_auth"],
        options["error"]["icom_no_private_password"],
        options["step"]["connection_test_auth_icom"]["description"],
        options["step"]["connection_test_auth_icom_reset"]["description"],
    ):
        old = text.index("old device app that connects only locally")
        assert old < text.index("current app (HomeCom Easy, MyBuderus)"), text
        assert "MyDevice, EasyRemote or IVT Anywhere" in text
        assert "does not always set it on the gateway" in text
    for text in (
        options["error"]["icom_invalid_auth"],
        options["error"]["icom_no_private_password"],
        options["step"]["connection_test_auth_icom"]["description"],
        options["step"]["connection_test_auth_icom_reset"]["description"],
    ):
        assert "same Wi-Fi as the gateway" in text
        for wrong in ("Home Assistant sets", "integration sets", "remove the gateway"):
            assert wrong not in text


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_the_missing_password_hint_names_the_old_device_app_first(path):
    """X141: in every language, the old device apps come before the current
    app, and the setup and the access dialog give the same hint."""
    data = _load(path)
    hints = (
        data["options"]["error"]["icom_no_private_password"],
        data["options"]["step"]["connection_test_auth_icom_reset"]["description"],
    )
    assert data["config"]["error"]["p16_icom_no_private_password"] == hints[0]
    for text in hints:
        old = text.index("MyDevice, EasyRemote")
        assert "IVT Anywhere" in text, path
        assert old < text.index("HomeCom Easy, MyBuderus"), path
        assert "{" not in text and "}" not in text, path


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_the_wrong_password_hint_names_the_old_device_app_first(path):
    """P65: when the private password does not fit, the advice to set it
    again names the old device apps before the current app as well."""
    options = _load(path)["options"]
    for text in (
        options["error"]["icom_invalid_auth"],
        options["step"]["connection_test_auth_icom"]["description"],
    ):
        old = text.index("MyDevice, EasyRemote")
        assert "IVT Anywhere" in text, path
        assert old < text.index("HomeCom Easy, MyBuderus"), path
        assert "{" not in text and "}" not in text, path


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_both_icom_password_hints_give_the_same_explanation(path):
    options = _load(path)["options"]
    hints = [
        options["error"]["icom_invalid_auth"],
        options["step"]["connection_test_auth_icom"]["description"],
    ]
    # The explanation after the cause label is the same in both texts and
    # names the pairing, setting it again and the display password.
    tails = [hint.rsplit(":", 1)[1].strip() for hint in hints]
    assert tails[0] == tails[1], path
    assert tails[0].count(". ") >= 3, path
