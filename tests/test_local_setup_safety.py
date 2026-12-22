"""P39: local setup and token change stay understandable and safe."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating import local_flow as flow
from custom_components.bosch_buderus_heating.config_flow import (
    BoschBuderusOptionsFlow,
)
from custom_components.bosch_buderus_heating.configuration import LOCAL_KIND
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_enrollment import (
    LocalEnrollmentError,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition

INTEGRATION = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"


@pytest.mark.parametrize(
    ("problem", "key"),
    [
        pytest.param(
            "invalid_credentials", "local_invalid_credentials", id="invalid_access_data"
        ),
        # 401 from the sign-in port
        pytest.param("unauthorized", "local_invalid_credentials", id="unauthorized"),
        ("forbidden", "local_auth_forbidden"),  # 403 from the sign-in port
        # 401 from the data port
        pytest.param("token_rejected", "local_token_rejected", id="key_rejected"),
        ("resource_forbidden", "local_resource_forbidden"),  # 403 from the data port
        ("physical_confirmation_required", "local_unlock_required"),  # 412
        # 507
        pytest.param(
            "token_database_full", "local_token_database_full", id="key_storage_full"
        ),
        pytest.param(
            "token_creation_uncertain",
            "local_creation_uncertain",
            id="key_creation_uncertain",
        ),
        ("enrollment_completion_uncertain", "local_completion_uncertain"),
        ("interface", "local_interface_required"),
        ("redirect_rejected", "local_invalid_response"),
        ("http_error", "local_invalid_response"),
        ("identity_invalid", "local_invalid_response"),
    ],
)
def test_each_failure_has_its_own_message(problem, key) -> None:
    assert flow.local_error(problem) == key


def test_every_message_is_translated() -> None:
    keys = {
        "local_auth_forbidden",
        "local_creation_uncertain",
        "local_invalid_credentials",
        "local_unlock_required",
        "local_token_database_full",
        "local_token_rejected",
        "local_resource_forbidden",
    }
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        data = json.loads((INTEGRATION / name).read_text(encoding="utf-8"))
        for section in ("config", "options"):
            assert keys <= set(data[section]["error"]), (name, section)
        assert "keep" in data["selector"]["local_method"]["options"], name
        assert data["issues"]["local_certificate_changed"]["description"], name
        for section in ("config", "options"):
            # The warning before keeping a token after a certificate change.
            keep = data[section]["step"]["local_method_keep"]["description"]
            assert "**" in keep and len(keep) > 300, (name, section)


# --------------------------------------------- keep the current token


def _handler(hass, *, stored: bool):
    handler = BoschBuderusOptionsFlow(SimpleNamespace(entry_id="entry"))
    handler.hass = hass
    handler._local_guard = lambda step: None
    handler._local_edit = SimpleNamespace(
        context=SimpleNamespace(
            identity=SimpleNamespace(connection_id="lan"), endpoint="gateway-a"
        )
    )
    connection = SimpleNamespace(kind=LOCAL_KIND, to_data=lambda: {"local": True})
    snapshot = SimpleNamespace(connections={"lan": connection} if stored else {})
    handler._local_management = lambda: SimpleNamespace(current=lambda: snapshot)
    handler._local_active = lambda: True
    handler._local_start = AsyncMock(return_value={"type": "form", "step_id": "next"})
    return handler


async def test_a_certificate_change_can_keep_the_current_key(hass) -> None:
    handler = _handler(hass, stored=True)
    journal = SimpleNamespace(import_token=AsyncMock(return_value="record"))
    access = SimpleNamespace(
        credentials=SimpleNamespace(token="stored-token"), endpoint="gateway-a"
    )
    offered = []
    original = flow.translated_selection

    def capture(values, key):
        offered.append(tuple(values))
        return original(values, key)

    with (
        patch.object(flow, "load_local_access", return_value=access),
        patch.object(flow, "enrollment_journal", return_value=journal),
        patch.object(flow, "translated_selection", side_effect=capture),
    ):
        form = await handler.async_step_local_method()
        # The new sign-in comes first and is preselected; keeping is warned.
        assert offered[-1] == ("label", "keep", "token")
        assert form["step_id"] == "local_method_keep"
        assert form["data_schema"]({})["method"] == "label"
        journal.import_token.assert_not_awaited()
        result = await handler.async_step_local_method_keep({"method": "keep"})
    assert result["step_id"] == "next"
    assert journal.import_token.await_args.args[1] == "stored-token"
    handler._local_start.assert_awaited_once()


async def test_without_a_stored_key_only_the_usual_methods_are_offered(
    hass,
) -> None:
    handler = _handler(hass, stored=False)
    offered = []
    original = flow.translated_selection

    def capture(values, key):
        offered.append(tuple(values))
        return original(values, key)

    journal = SimpleNamespace(import_token=AsyncMock(return_value="record"))
    with (
        patch.object(flow, "translated_selection", side_effect=capture),
        patch.object(flow, "enrollment_journal", return_value=journal),
    ):
        form = await handler.async_step_local_method()
        result = await handler.async_step_local_method({"method": "keep"})
    assert offered[-1] == ("label", "token")
    assert form["step_id"] == "local_method"
    assert result["type"] == "abort"
    journal.import_token.assert_not_awaited()  # nothing to keep: nothing sent


async def test_a_new_address_never_receives_the_stored_key(hass) -> None:
    """Keep is offered only for the same gateway address (review P39)."""
    handler = _handler(hass, stored=True)
    access = SimpleNamespace(
        credentials=SimpleNamespace(token="stored-token"), endpoint="gateway-b"
    )
    with patch.object(flow, "load_local_access", return_value=access):
        assert handler._stored_local_token() is None


async def test_a_failing_keep_is_shown_on_the_form(hass) -> None:
    handler = _handler(hass, stored=True)
    access = SimpleNamespace(
        credentials=SimpleNamespace(token="stored-token"), endpoint="gateway-a"
    )
    journal = SimpleNamespace(
        import_token=AsyncMock(
            side_effect=LocalEnrollmentError("enrollment_retry_later")
        )
    )
    with (
        patch.object(flow, "load_local_access", return_value=access),
        patch.object(flow, "enrollment_journal", return_value=journal),
    ):
        result = await handler.async_step_local_method({"method": "keep"})
    assert result["type"] == "form"
    assert result["errors"] == {"base": "local_rate_limited"}


# ----------------------------------------------- runtime notices


def test_a_refused_access_is_shown_as_denied() -> None:
    from custom_components.bosch_buderus_heating import connection_status as status

    texts = status._TEXTS
    assert texts["de"]["access_denied"] and texts["en"]["access_denied"]


async def test_a_changed_certificate_creates_a_repair_note(hass: HomeAssistant) -> None:
    from custom_components.bosch_buderus_heating.managed_local import LocalSource
    from tests.ha_test_helpers import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN, version=4)
    entry.add_to_hass(hass)
    source = SimpleNamespace(
        connection=SimpleNamespace(
            factory=SimpleNamespace(hass=hass, entry=entry), identifier="lan"
        ),
        binding_id="local",
    )
    source._certificate_issue_id = lambda: LocalSource._certificate_issue_id(source)
    issue_id = source._certificate_issue_id()
    assert issue_id.startswith("local_certificate_changed_" + entry.entry_id)
    registry = ir.async_get(hass)
    LocalSource._certificate_issue(source, LocalCondition.CERTIFICATE_CHANGED)
    issue = registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None and not issue.is_fixable
    assert issue.translation_key == "local_certificate_changed"
    # Scoped like every managed repair, so the orphan cleanup finds it.
    assert issue.data == {
        "entry_id": entry.entry_id,
        "connection_id": "lan",
        "binding_id": "local",
    }
    LocalSource._certificate_issue(source, LocalCondition.UNAVAILABLE)
    assert registry.async_get_issue(DOMAIN, issue_id)
    LocalSource._certificate_issue(source, LocalCondition.READY)
    assert registry.async_get_issue(DOMAIN, issue_id) is None


def test_only_own_errors_carry_a_code(caplog) -> None:
    """ERR-8: the text of a foreign error is never read as a code."""
    from custom_components.bosch_buderus_heating.configuration import (
        ConfigurationError,
    )

    assert flow.local_error(ValueError("timeout")) == "local_unexpected"
    assert flow.local_error(KeyError("timeout")) == "local_unexpected"
    assert flow.local_error(ConfigurationError("timeout")) == "local_timeout"
    assert (
        flow.local_error(LocalEnrollmentError("local_enrollment_storage_failed"))
        == "local_storage_failed"
    )
    caplog.set_level("DEBUG")
    assert (
        flow.reported_local_error(ValueError("synthetic-private-text"))
        == "local_unexpected"
    )
    warning = next(r for r in caplog.records if r.levelname == "WARNING")
    assert warning.message == "A local setup step failed unexpectedly (ValueError)"
    assert any(r.exc_info for r in caplog.records if r.levelname == "DEBUG")
    caplog.clear()
    assert flow.reported_local_error(ConfigurationError("timeout")) == "local_timeout"
    assert not caplog.records


# --------------------------------------------- D21: reachable codes


_REACHABLE = {
    "local_already_connected": "local_identity_conflict",
    "local_stale_observation": "local_identity_unverified",
    "local_target_missing": "local_identity_unverified",
    "local_unverified_namespace": "local_identity_unverified",
    "local_target_unavailable": "local_configuration_changed",
    "local_target_changed": "local_configuration_changed",
    "unsupported_connection": "local_configuration_changed",
    "local_storage_upgrade_requires_stop": "local_busy",
    "authentication_in_progress": "local_busy",
    "unsupported_version": "local_storage_failed",
    "unsupported_minor_version": "local_storage_failed",
    "enrollment_journal_full": "local_storage_failed",
    "enrollment_storage_unconfirmed": "local_storage_failed",
    "invalid_enrollment_journal": "local_storage_failed",
    "response_too_large": "local_invalid_response",
    "duplicate_response": "local_invalid_response",
    "missing_response": "local_invalid_response",
    "wrong_resource": "local_invalid_response",
    "wrong_source": "local_invalid_response",
    "invalid_discovery": "local_invalid_response",
    "unsupported_discovery_port": "local_invalid_address",
    "no_usable_address": "local_invalid_address",
    "stale_observation": "local_configuration_changed",
}


@pytest.mark.parametrize(("code", "key"), sorted(_REACHABLE.items()))
def test_reachable_codes_get_a_text_instead_of_unexpected(code, key) -> None:
    """D21: a newer entry, a taken target or a full journal is named."""
    from custom_components.bosch_buderus_heating.configuration import (
        ConfigurationError,
    )

    assert flow.local_error(code) == key
    assert flow.local_error(ConfigurationError(code)) == key
    assert flow.reported_local_error(ConfigurationError(code)) == key


def test_identity_reasons_and_probe_problems_all_have_a_text() -> None:
    """Every reason a mismatch reports and every probe problem is mapped."""
    from typing import get_args

    from custom_components.bosch_buderus_heating.gateway_identity import (
        MatchReason,
    )
    from custom_components.bosch_buderus_heating.local_probe import (
        LocalProbeError,
        ProbeProblem,
    )

    reasons = set(get_args(MatchReason.__value__)) - {"matched"}
    for reason in reasons:
        assert flow.local_error("local_" + reason) != "local_unexpected", reason
    for problem in ProbeProblem:
        assert flow.local_error(LocalProbeError(problem)) != "local_unexpected", problem


def test_the_texts_of_the_reachable_codes_exist() -> None:
    keys = set(_REACHABLE.values())
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        data = json.loads((INTEGRATION / name).read_text(encoding="utf-8"))
        for section in ("config", "options"):
            assert keys <= set(data[section]["error"]), (name, section)
