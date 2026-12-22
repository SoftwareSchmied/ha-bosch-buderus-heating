"""The cloud refuses the data of a gateway with HTTP 428 (#146).

The cycles are real: a coordinator refreshes against a client whose bulk
answers go through the real parser, with a clock the tests move.
"""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import refresh_outage
from custom_components.bosch_buderus_heating.access_precondition import (
    PRECONDITION_BACKOFF,
    AccessPrecondition,
    access_diagnostics,
    forget_entry_access,
    gateway_access,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    _cycle_failure_category,
)
from custom_components.bosch_buderus_heating.discovery import ROOT_RESOURCE_PATHS
from custom_components.bosch_buderus_heating.item_errors import (
    MAX_RECENT_ITEM_ERRORS,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    PointTError,
    ResourceError,
    ResourcePasswordChanged,
    ResourcePreconditionRequired,
)
from custom_components.bosch_buderus_heating.pointt.metrics import RequestMetrics
from custom_components.bosch_buderus_heating.pointt.parsers import (
    parse_batch_response,
    parse_gateway,
)
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from tests.ha_test_helpers import MockConfigEntry
from tests.test_coordinator import _coordinator, _resource, _snapshot, _success

CORE_ROOTS = frozenset(
    {
        "/system",
        "/gateway",
        "/heatingCircuits",
        "/dhwCircuits",
        "/heatSources",
        "/notifications",
        "/solarCircuits",
    }
)
TRANSLATIONS = Path(coordinator_module.__file__).parent / "translations"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@contextmanager
def clock():
    current = Clock()
    with (
        patch.object(coordinator_module, "monotonic", current),
        patch.object(refresh_outage, "monotonic", current),
    ):
        yield current


def _refusing_client(*, refuse: set[str] | frozenset[str] = CORE_ROOTS) -> AsyncMock:
    """A cloud that refuses the core paths with 428 and answers the rest with
    a gateway 404, through the real bulk parser."""
    client = AsyncMock()
    client.metrics = RequestMetrics()

    def answer(gateway: str, paths: tuple[str, ...]):
        items = []
        for path in paths:
            if path in refuse:
                items.append(
                    {
                        "resourcePath": path,
                        "serverStatus": 428,
                        "errorId": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
                        "code": 428,
                        "message": "Precondition Required for gateway 101506113",
                        "internal": "must-not-be-kept",
                    }
                )
            else:
                items.append(
                    {
                        "resourcePath": path,
                        "serverStatus": 200,
                        "gatewayResponse": {"status": 404},
                    }
                )
        return parse_batch_response(
            [{"gatewayId": gateway, "resourcePaths": items}],
            gateway_id=gateway,
            requested_paths=paths,
        )

    client.get_resources_bulk.side_effect = answer
    return client


def _issue(hass: HomeAssistant, coordinator: BoschBuderusDataUpdateCoordinator):
    return ir.async_get(hass).async_get_issue(
        DOMAIN, coordinator._precondition_issue_id()
    )


# ---- the error category -------------------------------------------------


def test_a_428_item_is_its_own_error_category() -> None:
    results = parse_batch_response(
        [
            {
                "gatewayId": "gw",
                "resourcePaths": [{"resourcePath": "/system", "serverStatus": 428}],
            }
        ],
        gateway_id="gw",
        requested_paths=("/system",),
    )
    assert isinstance(results[0].error, ResourcePreconditionRequired)
    assert isinstance(results[0].error, ResourceError)
    assert results[0].status == 428 and results[0].fallback_reason is None
    assert _cycle_failure_category(list(results)) == "precondition_required"


def test_failed_item_keeps_only_redacted_allowlisted_fields() -> None:
    results = parse_batch_response(
        [
            {
                "gatewayId": "gw",
                "resourcePaths": [
                    {
                        "resourcePath": "/system",
                        "serverStatus": 428,
                        "errorId": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
                        "code": 428,
                        "message": "Needs user a.b@example.org at 192.168.1.20 "
                        "gateway 101506113 token abcdefghijklmnopqrstuvwxyz0123",
                        "description": "Precondition Required",
                        "details": {"reason": "pairing", "serial": "SN-1234567"},
                        "authorization": "Bearer secret-token",
                        "gatewayId": "101506113",
                    }
                ],
            }
        ],
        gateway_id="gw",
        requested_paths=("/system",),
    )
    details = results[0].error_details
    assert details is not None
    assert set(details) <= {"code", "description", "details", "errorId", "message"}
    assert details["code"] == "428"
    assert details["description"] == "Precondition Required"
    assert details["details"]["reason"] == "pairing"
    flat = json.dumps(details)
    for private in (
        "a.b@example.org",
        "192.168.1.20",
        "101506113",
        "abcdefghijklmnopqrstuvwxyz",
        "SN-1234567",
        "secret-token",
    ):
        assert private not in flat


@pytest.mark.parametrize(
    ("message", "private"),
    [
        ("Gateway 0A:1B:2C:3D:4E:5F not reachable", "0A:1B:2C:3D:4E:5F"),
        ("Gateway 0a-1b-2c-3d-4e-5f not reachable", "0a-1b-2c-3d-4e-5f"),
        ("Gateway 0a1b.2c3d.4e5f not reachable", "0a1b.2c3d.4e5f"),
        ("No route to fd12:3456:789a::1 from here", "fd12:3456:789a::1"),
        ("No route to ::1 from here", "::1"),
        (
            "No route to 2001:db8:85a3:0:0:8a2e:370:7334 from here",
            "2001:db8:85a3:0:0:8a2e:370:7334",
        ),
    ],
)
def test_failed_item_text_hides_mac_and_ipv6_addresses(message, private) -> None:
    """X84 (14-01): addresses with colons were kept in the error texts."""
    results = parse_batch_response(
        [
            {
                "gatewayId": "gw",
                "resourcePaths": [
                    {
                        "resourcePath": "/system",
                        "serverStatus": 428,
                        "message": message,
                        "details": [message],
                    }
                ],
            }
        ],
        gateway_id="gw",
        requested_paths=("/system",),
    )
    details = results[0].error_details
    assert details is not None
    flat = json.dumps(details)
    assert private not in flat
    assert details["message"].startswith(message.split()[0])
    assert "[redacted]" in details["message"]
    assert details["details"] == [details["message"]]


@pytest.mark.parametrize(
    ("code", "kept"),
    [
        (428, "428"),
        ("428", "428"),
        ("E_42", "E_42"),
        ("PRECONDITION_REQUIRED", "PRECONDITION_REQUIRED"),
        ("HTTP_404_NOT_FOUND", "HTTP_404_NOT_FOUND"),
        ("EMS_ERROR_A11", "EMS_ERROR_A11"),
        ("gateway.connection.timeout", "gateway.connection.timeout"),
        (101506113, "other"),
        ("12345678", "other"),
        ("SN-1234567", "other"),
        ("10.0.0.1", "other"),
        ("0a-1b-2c-3d-4e-5f", "other"),
        ("101506113", "other"),
        ("0a1b2c3d4e5f", "other"),
        ("7c9e6679-7425-40de-944b-e07fc1f90ae7", "other"),
        ("a" * 30, "other"),
        ("bad code", "other"),
    ],
)
def test_failed_item_keeps_only_short_or_plain_codes(code, kept) -> None:
    """X84 (14-01): a long number such as a gateway ID is no error code."""
    results = parse_batch_response(
        [
            {
                "gatewayId": "gw",
                "resourcePaths": [
                    {
                        "resourcePath": "/system",
                        "serverStatus": 428,
                        "code": code,
                        "errorId": code,
                    }
                ],
            }
        ],
        gateway_id="gw",
        requested_paths=("/system",),
    )
    assert results[0].error_details == {"code": kept, "errorId": kept}


def test_error_text_keeps_clock_times_and_plain_words() -> None:
    from custom_components.bosch_buderus_heating.pointt.redaction import (
        safe_error_text,
    )

    assert safe_error_text("Retry at 12:30:45, please") == "Retry at 12:30:45, please"
    assert safe_error_text("Error:: dead-beef") == "Error:: dead-beef"
    # A marker in the input is no marker: only removed parts get one.
    assert safe_error_text("a\x00b [redacted]") == "a b redacted"
    # A marker cut off at the limit is left out, not shown in part.
    words = "ab " * 38
    assert safe_error_text(words + "101506113 tail") == words.strip()


# ---- the gateway list: flags only ---------------------------------------


def test_gateway_list_keeps_only_presence_flags_of_the_passcodes() -> None:
    gateway = parse_gateway(
        {
            "deviceId": "gw-1",
            "deviceType": "icom",
            "userPassword": "my-personal-secret",
            "gatewayPassword": None,
        }
    )
    assert gateway.user_password_set is True
    assert gateway.gateway_password_set is False
    assert "my-personal-secret" not in repr(gateway)
    absent = parse_gateway({"deviceId": "gw-2"})
    assert absent.user_password_set is None and absent.gateway_password_set is None
    assert (
        parse_gateway({"deviceId": "gw-3", "userPassword": ""}).user_password_set
        is False
    )


# ---- real cycles: discovery ---------------------------------------------


async def test_refused_discovery_raises_a_repair_and_backs_off(
    hass: HomeAssistant,
) -> None:
    client = _refusing_client()
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()

        assert not coordinator.last_update_success
        assert client.get_resources_bulk.await_count == 1
        issue = _issue(hass, coordinator)
        assert issue is not None
        assert issue.translation_key == "gateway_precondition"
        assert issue.is_fixable is False
        report = coordinator.last_failed_refresh.diagnostics()
        assert report is not None and report["category"] == "precondition_required"

        # Within the first pause the cloud is not asked, however often HA wakes.
        for _ in range(4):
            now.now += 60
            await coordinator.async_refresh()
        assert client.get_resources_bulk.await_count == 1

        # The pause grows with each refusal: 5, 15, 30, 60 minutes, then 60.
        waited = []
        for _ in range(5):
            before = coordinator.gateway_access.precondition.until
            now.now = max(now.now, before) + 1
            await coordinator.async_refresh()
            waited.append(coordinator.gateway_access.precondition.until - now.now)
        assert client.get_resources_bulk.await_count == 6
        assert [round(item / 60) for item in waited] == [15, 30, 60, 60, 60]


async def test_the_repair_goes_when_data_arrives(hass: HomeAssistant) -> None:
    client = _refusing_client()
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        assert _issue(hass, coordinator) is not None

        # The pairing was repaired: the cloud answers with data.
        client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
            _success(path, 1.0)
            if path in CORE_ROOTS
            else BatchItemResult(gateway, path, 404)
            for path in paths
        )
        now.now += PRECONDITION_BACKOFF[0].total_seconds() + 1
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert _issue(hass, coordinator) is None
    assert not coordinator.gateway_access.precondition.active


async def test_a_refusal_with_other_failures_in_the_majority_is_no_precondition(
    hass: HomeAssistant,
) -> None:
    """One 428 among server errors is an outage, not a missing precondition."""
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
        BatchItemResult(gateway, path, 428, error=None, server_status=428)
        if index == 0
        else BatchItemResult(gateway, path, 500, server_status=500)
        for index, path in enumerate(paths)
    )
    client.get_resource.side_effect = PointTError()
    coordinator = _coordinator(hass, client)
    with clock():
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert _issue(hass, coordinator) is None


# ---- real cycles: a later refresh ---------------------------------------


async def test_a_later_refresh_refused_with_428_raises_the_repair(
    hass: HomeAssistant,
) -> None:
    client = _refusing_client(refuse=frozenset({"/system/a", "/system/b"}))
    coordinator = _coordinator(hass, client)
    paths = ("/system/a", "/system/b")
    coordinator.resources = {path: _resource(path, 1.0) for path in paths}
    coordinator.data = {
        path: _snapshot(resource) for path, resource in coordinator.resources.items()
    }
    coordinator._paths_by_group = {PollGroup.FAST: paths}
    with clock() as now:
        await coordinator.async_refresh()

        assert not coordinator.last_update_success
        assert _issue(hass, coordinator) is not None
        # No breaker: the gateway answers, the cloud refuses.
        assert coordinator._gateway_failure_count == 0
        assert client.get_resources_bulk.await_count == 1
        now.now += 60
        await coordinator.async_refresh()
        assert client.get_resources_bulk.await_count == 1  # paused

        client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
            _success(path, 2.0) for path in paths
        )
        now.now += PRECONDITION_BACKOFF[0].total_seconds() + 1
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert _issue(hass, coordinator) is None
    assert all(coordinator.data[path].resource.value == 2.0 for path in paths)


# ---- diagnostics ---------------------------------------------------------


async def test_failed_items_are_counted_and_listed_redacted(
    hass: HomeAssistant,
) -> None:
    client = _refusing_client()
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        now.now += PRECONDITION_BACKOFF[0].total_seconds() + 1
        await coordinator.async_refresh()
        entry_id = coordinator.config_entry.entry_id
        report = access_diagnostics(hass, entry_id, now.now)

    assert len(report) == 1
    errors = report[0]["bulk_item_errors"]
    assert errors["status_counts"]["428"] == 2 * len(
        CORE_ROOTS & set(ROOT_RESOURCE_PATHS)
    )
    assert 0 < len(errors["recent"]) <= MAX_RECENT_ITEM_ERRORS
    first = errors["recent"][0]
    assert first["status"] == 428 and first["error"] == "ResourcePreconditionRequired"
    assert first["count"] == 2  # the same failure again counts up its entry
    assert first["details"]["code"] == "428"
    flat = json.dumps(report)
    assert "101506113" not in flat and "must-not-be-kept" not in flat
    assert report[0]["precondition"]["active"] is True
    assert report[0]["precondition"]["refusals_in_a_row"] == 2


def test_gateway_flags_are_kept_without_values_and_not_overwritten(
    hass: HomeAssistant,
) -> None:
    access = gateway_access(hass, "entry", "gw")
    access.note_gateway(
        Gateway("gw", user_password_set=True, gateway_password_set=False)
    )
    access.note_gateway(Gateway("gw"))  # a stored gateway reports nothing
    report = access_diagnostics(hass, "entry", 0.0)
    assert report[0]["gateway_list"] == {
        "user_password_set": True,
        "gateway_password_set": False,
    }


def test_the_recent_list_is_bounded() -> None:
    access = AccessPrecondition()
    assert access.refused(0.0) == PRECONDITION_BACKOFF[0].total_seconds()
    from custom_components.bosch_buderus_heating.item_errors import ItemErrorLog

    log = ItemErrorLog()
    log.record(
        BatchItemResult("gw", f"/system/p{index}", 428, server_status=428)
        for index in range(MAX_RECENT_ITEM_ERRORS + 7)
    )
    report = log.diagnostics()
    assert len(report["recent"]) == MAX_RECENT_ITEM_ERRORS
    assert report["status_counts"] == {"428": MAX_RECENT_ITEM_ERRORS + 7}


async def test_unloading_the_entry_ends_pause_counts_and_note(
    hass: HomeAssistant,
) -> None:
    client = _refusing_client()
    coordinator = _coordinator(hass, client)
    with clock():
        await coordinator.async_refresh()
        assert _issue(hass, coordinator) is not None
        forget_entry_access(hass, coordinator.config_entry.entry_id)
        assert _issue(hass, coordinator) is None
        assert access_diagnostics(hass, coordinator.config_entry.entry_id, 0.0) == []
        # A new coordinator (reload) asks at once and finds the refusal again.
        again = BoschBuderusDataUpdateCoordinator(
            hass,
            client,
            Gateway("gateway-one", device_type="MX300"),
            coordinator.config_entry,
        )
        await again.async_refresh()
    assert client.get_resources_bulk.await_count == 2
    assert _issue(hass, again) is not None


async def test_a_reload_asks_at_once_and_clears_the_note(hass: HomeAssistant) -> None:
    """The real unload of the entry ends the pause: reloading retries now."""
    from unittest.mock import MagicMock

    from custom_components.bosch_buderus_heating import async_unload_entry
    from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry

    client = _refusing_client()
    coordinator = _coordinator(hass, client)
    with clock():
        await coordinator.async_refresh()
        assert coordinator.gateway_access.precondition.active
        entry = coordinator.config_entry
        entry.runtime_data = MagicMock(spec=ManagedEntry)
        entry.runtime_data.unload = AsyncMock(return_value=True)
        assert await async_unload_entry(hass, entry)
        assert _issue(hass, coordinator) is None
        assert access_diagnostics(hass, entry.entry_id, 0.0) == []
        assert (
            gateway_access(hass, entry.entry_id, "gateway-one").precondition.remaining(
                1000.0
            )
            == 0
        )


# ---- texts ---------------------------------------------------------------


def test_the_repair_text_exists_in_every_language() -> None:
    files = sorted(TRANSLATIONS.glob("*.json"))
    assert len(files) == 19
    for path in [*files, TRANSLATIONS.parent / "strings.json"]:
        issue = json.loads(path.read_text(encoding="utf-8"))["issues"][
            "gateway_precondition"
        ]
        assert issue["title"].strip(), path.name
        assert len(issue["description"]) > 150, path.name
        assert "428" in issue["description"], path.name


# The old advice to set or confirm the personal password of the gateway, as
# each language worded it: the app offers no such step for a gateway that is
# already added, so the notice must not ask for it.
SET_PASSWORD_ADVICE = {
    "bg": "задайте или потвърдете личната му парола",
    "cs": "nastavte nebo potvrďte její osobní heslo",
    "da": "vælg eller bekræft dens personlige adgangskode",
    "de": "setze oder bestätige sein persönliches Passwort",
    "el": "ορίστε ή επιβεβαιώστε τον προσωπικό της κωδικό",
    "en": "set or confirm its personal password",
    "es": "define o confirma su contraseña personal",
    "fi": "aseta tai vahvista sen henkilökohtainen salasana",
    "fr": "définissez ou confirmez son mot de passe personnel",
    "ga": "socraigh nó deimhnigh a phasfhocal pearsanta",
    "hr": "postavite ili potvrdite njegovu osobnu lozinku",
    "it": "imposta o conferma la sua password personale",
    "nb": "angi eller bekreft det personlige passordet",
    "nl": "stel het persoonlijke wachtwoord in of bevestig het",
    "pl": "ustaw lub potwierdź jej osobiste hasło",
    "pt": "defina ou confirme a sua palavra-passe pessoal",
    "sk": "nastavte alebo potvrďte jej osobné heslo",
    "sl": "nastavite ali potrdite njegovo osebno geslo",
    "sv": "ange eller bekräfta dess personliga lösenord",
}
# What the notice asks instead, per language: check the app signed in with
# the same account, and add the gateway again there after its personal
# password was reset or changed (the app asks for it while adding).
PRECONDITION_ADVICE = {
    "bg": ("същия акаунт", "личната парола", "добавете отново"),
    "cs": ("stejným účtem", "osobní heslo", "znovu přidejte"),
    "da": ("samme konto", "personlige adgangskode", "tilføj den igen"),
    "de": ("demselben Konto", "persönliche Passwort", "füge es erneut hinzu"),
    "el": ("ίδιο λογαριασμό", "προσωπικό κωδικό", "προσθέστε την ξανά"),
    "en": ("same account", "personal password", "add it again"),
    "es": ("misma cuenta", "contraseña personal", "vuelve a añadirla"),
    "fi": ("samalla tilillä", "henkilökohtaista salasanaa", "lisää se uudelleen"),
    "fr": ("même compte", "mot de passe personnel", "ajoutez-la de nouveau"),
    "ga": ("cuntas céanna", "pasfhocal pearsanta", "cuir leis arís"),
    "hr": ("istim računom", "osobnu lozinku", "ponovno ga dodajte"),
    "it": ("stesso account", "password personale", "aggiungilo di nuovo"),
    "nb": ("samme konto", "personlige passordet", "legger den til på nytt"),
    "nl": ("hetzelfde account", "persoonlijke wachtwoord", "voeg hem opnieuw toe"),
    "pl": ("to samo konto", "osobiste hasło", "dodaj ją ponownie"),
    "pt": ("mesma conta", "palavra-passe pessoal", "adicione-o novamente"),
    "sk": ("rovnakým účtom", "osobné heslo", "znova pridajte"),
    "sl": ("istim računom", "osebno geslo", "znova dodajte"),
    "sv": ("samma konto", "personliga lösenordet", "lägger till den igen"),
}


def _precondition_description(path: Path) -> str:
    issues = json.loads(path.read_text(encoding="utf-8"))["issues"]
    return str(issues["gateway_precondition"]["description"])


def test_the_428_notice_asks_to_add_the_gateway_again_not_to_set_a_passcode() -> None:
    files = sorted(TRANSLATIONS.glob("*.json"))
    assert {path.stem for path in files} == set(SET_PASSWORD_ADVICE)
    assert set(PRECONDITION_ADVICE) == set(SET_PASSWORD_ADVICE)
    for path in files:
        text = _precondition_description(path)
        assert SET_PASSWORD_ADVICE[path.stem].casefold() not in text.casefold(), (
            path.name
        )
        for part in PRECONDITION_ADVICE[path.stem]:
            assert part.casefold() in text.casefold(), (path.name, part)
    assert _precondition_description(
        TRANSLATIONS.parent / "strings.json"
    ) == _precondition_description(TRANSLATIONS / "en.json")


@pytest.mark.parametrize(
    ("language", "setting"),
    [("en", r"\b(?:set|confirm)\b"), ("de", r"\b(?:setze|bestätige)\b")],
    ids=["en", "de"],
)
def test_no_sentence_of_the_precondition_notice_asks_to_set_the_personal_passcode(
    language: str, setting: str
) -> None:
    password = {"en": "personal password", "de": "persönliche"}[language]
    text = _precondition_description(TRANSLATIONS / f"{language}.json")
    sentences = [part for part in re.split(r"(?<=[.;])\s+", text) if password in part]
    assert sentences, language
    for sentence in sentences:
        assert not re.search(setting, sentence, re.IGNORECASE), sentence


# ---- P01.8: HTTP 423 and the app named in the notice -----------------------


def _status_client(status: int, *, refuse=CORE_ROOTS) -> AsyncMock:
    """A cloud that answers the core paths with one refusal status and the rest
    with a gateway 404, through the real bulk parser."""
    client = AsyncMock()
    client.metrics = RequestMetrics()

    def answer(gateway: str, paths: tuple[str, ...]):
        return parse_batch_response(
            [
                {
                    "gatewayId": gateway,
                    "resourcePaths": [
                        {"resourcePath": path, "serverStatus": status}
                        if path in refuse
                        else {
                            "resourcePath": path,
                            "serverStatus": 200,
                            "gatewayResponse": {"status": 404},
                        }
                        for path in paths
                    ],
                }
            ],
            gateway_id=gateway,
            requested_paths=paths,
        )

    client.get_resources_bulk.side_effect = answer
    return client


def _branded(
    hass: HomeAssistant, client: AsyncMock, *, brand: str | None, device_type: str
) -> BoschBuderusDataUpdateCoordinator:
    client.metrics = RequestMetrics()
    entry = MockConfigEntry(domain=DOMAIN, data={"brand": brand} if brand else {})
    entry.add_to_hass(hass)
    return BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gateway-one", device_type=device_type), entry
    )


def test_a_423_item_is_its_own_error_category() -> None:
    results = parse_batch_response(
        [
            {
                "gatewayId": "gw",
                "resourcePaths": [{"resourcePath": "/system", "serverStatus": 423}],
            }
        ],
        gateway_id="gw",
        requested_paths=("/system",),
    )
    assert isinstance(results[0].error, ResourcePasswordChanged)
    assert _cycle_failure_category(list(results)) == "password_changed"


async def test_a_refused_discovery_with_423_names_the_changed_passcode(
    hass: HomeAssistant,
) -> None:
    client = _status_client(423)
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
        issue = _issue(hass, coordinator)
        assert issue is not None
        assert issue.translation_key == "gateway_password_changed"
        assert issue.translation_placeholders == {"app": "HomeCom Easy / MyBuderus"}
        assert issue.is_fixable is False
        report = coordinator.last_failed_refresh.diagnostics()
        assert report is not None and report["category"] == "password_changed"
        diagnostics = access_diagnostics(
            hass, coordinator.config_entry.entry_id, now.now
        )
        assert diagnostics[0]["precondition"]["status"] == 423
        # The pause of five minutes holds, as for 428.
        now.now += PRECONDITION_BACKOFF[0].total_seconds() - 1
        await coordinator.async_refresh()
        assert client.get_resources_bulk.await_count == 1
        now.now += 2
        await coordinator.async_refresh()
        assert client.get_resources_bulk.await_count == 2
        # Data arrives: the notice goes.
        client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
            _success(path, 1.0)
            if path in CORE_ROOTS
            else BatchItemResult(gateway, path, 404)
            for path in paths
        )
        now.now += PRECONDITION_BACKOFF[1].total_seconds() + 1
        await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert _issue(hass, coordinator) is None
    assert coordinator.gateway_access.precondition.status is None


@pytest.mark.parametrize(
    ("brand", "device_type", "app"),
    [
        ("bosch", "rrc2", "EasyControl"),
        ("buderus", "rrc2", "MyMode"),
        (None, "rrc2", "EasyControl / MyMode"),
        ("bosch", "K40", "HomeCom Easy"),
        ("buderus", "K40", "MyBuderus"),
        (None, "icom", "HomeCom Easy / MyBuderus"),
    ],
)
@pytest.mark.parametrize("status", [428, 423])
async def test_the_notice_names_the_app_of_the_device_type(
    hass: HomeAssistant, brand, device_type, app, status
) -> None:
    coordinator = _branded(
        hass, _status_client(status), brand=brand, device_type=device_type
    )
    with clock():
        await coordinator.async_refresh()
    issue = _issue(hass, coordinator)
    assert issue is not None
    assert issue.translation_placeholders == {"app": app}
    # X111: an iCom gateway whose list entry reports no personal password
    # gets the notice that names it (tests/test_precondition_icom_probe.py).
    assert issue.translation_key == (
        "gateway_password_changed"
        if status == 423
        else "gateway_precondition_personal_password"
        if device_type == "icom"
        else "gateway_precondition"
    )


async def test_a_single_423_beside_data_raises_no_notice(hass: HomeAssistant) -> None:
    client = _status_client(423, refuse=frozenset({"/system/a"}))
    coordinator = _coordinator(hass, client)
    paths = ("/system/a", "/system/b")
    coordinator.resources = {path: _resource(path, 1.0) for path in paths}
    coordinator.data = {
        path: _snapshot(resource) for path, resource in coordinator.resources.items()
    }
    coordinator._paths_by_group = {PollGroup.FAST: paths}

    def answer(gateway: str, requested: tuple[str, ...]):
        return tuple(
            BatchItemResult(
                gateway,
                path,
                423,
                error=ResourcePasswordChanged(path, 423),
                server_status=423,
            )
            if path == "/system/a"
            else _success(path, 2.0)
            for path in requested
        )

    client.get_resources_bulk.side_effect = answer
    with clock():
        await coordinator.async_refresh()
    assert _issue(hass, coordinator) is None
    assert not coordinator.gateway_access.precondition.active


async def test_a_later_refresh_refused_with_423_raises_the_notice(
    hass: HomeAssistant,
) -> None:
    client = _status_client(423, refuse=frozenset({"/system/a", "/system/b"}))
    coordinator = _coordinator(hass, client)
    paths = ("/system/a", "/system/b")
    coordinator.resources = {path: _resource(path, 1.0) for path in paths}
    coordinator.data = {
        path: _snapshot(resource) for path, resource in coordinator.resources.items()
    }
    coordinator._paths_by_group = {PollGroup.FAST: paths}
    with clock() as now:
        await coordinator.async_refresh()
        issue = _issue(hass, coordinator)
        assert issue is not None
        assert issue.translation_key == "gateway_password_changed"
        assert coordinator._gateway_failure_count == 0
        now.now += 60
        await coordinator.async_refresh()
        assert client.get_resources_bulk.await_count == 1  # paused
        client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
            _success(path, 2.0) for path in paths
        )
        now.now += PRECONDITION_BACKOFF[0].total_seconds() + 1
        await coordinator.async_refresh()
    assert _issue(hass, coordinator) is None


@pytest.mark.parametrize(
    "key",
    [
        "gateway_precondition",
        pytest.param("gateway_password_changed", id="gateway_code_changed"),
    ],
)
def test_the_notices_name_the_app_once(key: str) -> None:
    for path in (
        TRANSLATIONS.parent / "strings.json",
        TRANSLATIONS / "en.json",
        TRANSLATIONS / "de.json",
    ):
        issue = json.loads(path.read_text(encoding="utf-8"))["issues"][key]
        assert issue["description"].count("{app}") == 1, path.name
        assert re.findall(r"\{[a-z_]+\}", issue["description"]) == ["{app}"]
    # Every language names the app once and has no other placeholder.
    files = sorted(TRANSLATIONS.glob("*.json"))
    assert len(files) == 19
    for path in files:
        issue = json.loads(path.read_text(encoding="utf-8"))["issues"][key]
        assert re.findall(r"\{[a-z_]+\}", issue["description"]) == ["{app}"], path.name
