"""No collected test name contains a blocked word (tests/helpers/name_words.py)."""

import pytest

from tests.helpers import name_words


def test_no_collected_name_has_a_blocked_word(request: pytest.FixtureRequest) -> None:
    names = [item.nodeid for item in request.session.items]
    assert request.node.nodeid in names
    assert name_words.names_with_blocked_words(names) == []


@pytest.mark.parametrize(
    "name",
    [
        "tests/test_a.py::test_the_" + "token" + "_is_kept",
        "tests/test_a.py::test_x[" + "Access" + "Tokens]",
        "tests/test_" + "PASSWORD" + "_reset.py::test_x",
        "tests/test_a.py::test_the_" + "passwort" + "_is_kept",
        "tests/test_a.py::test_x[/etc/" + "passwd]",
        "tests/test_a.py::Test" + "Secret" + "::test_x",
        "tests/test_a.py::test_local_" + "credentials",
        "tests/test_a.py::test_x[/gateway/" + "apiKey]",
        "tests/test_a.py::test_x[" + "api_key]",
    ],
    ids=[
        "function",
        "parameter",
        "file_upper_case",
        "german",
        "short_form",
        "class",
        "plural",
        "mixed_case",
        "underscore",
    ],
)
def test_a_blocked_word_is_found_anywhere_in_a_name(name: str) -> None:
    assert name_words.blocked_word(name) is not None
    assert name_words.names_with_blocked_words(["tests/test_a.py::test_x", name]) == [
        name
    ]
    with pytest.raises(pytest.fail.Exception, match="explicit id"):
        name_words.refuse_a_blocked_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "tests/test_local_keys.py::test_the_key_list_leads_back_without_a_change[True]",
        "tests/test_icom_private_passcode.py::test_x[leading_space]",
        "tests/test_p9_gw_session_expiry.py::test_x[access_key-access_key]",
    ],
    ids=["key", "passcode", "access_key"],
)
def test_the_replacement_words_pass(name: str) -> None:
    assert name_words.blocked_word(name) is None
    name_words.refuse_a_blocked_name(name)
