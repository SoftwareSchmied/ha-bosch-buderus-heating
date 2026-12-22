"""X89: setup gaps of a cloud added later and of the additional cloud.

An outage of the additional cloud (Bacon) no longer blocks the device search
of the options: the heating gateways stay selectable and the stored selection
of the additional cloud is kept, as in the first setup. An iCom system set up
without a cloud joins a cloud added later after a comparison of its values.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bosch_buderus_heating import local_identity
from custom_components.bosch_buderus_heating.bacon.models import BaconError
from custom_components.bosch_buderus_heating.cloud_configuration import (
    connection_bacon_backoff,
)
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationError,
    load_configuration,
)
from custom_components.bosch_buderus_heating.configuration_access import (
    EntryConfiguration,
)
from custom_components.bosch_buderus_heating.icom_client import IcomError, IcomProblem
from custom_components.bosch_buderus_heating.icom_identity import (
    FALLBACK_PATHS,
    FIRMWARE_PATH,
    HARDWARE_PATH,
    OUTDOOR_PATH,
    PRESSURE_PATH,
    STARTS_PATH,
)
from custom_components.bosch_buderus_heating.icom_setup import (
    IcomVerification,
    local_only_configuration,
)
from custom_components.bosch_buderus_heating.local_identity import (
    verify_local_first_merges,
)
from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry
from custom_components.bosch_buderus_heating.pointt import RateLimited
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ResourceNotFound,
)
from tests.test_cloud_setup import backend as backend
from tests.test_cloud_setup import connect_dialog, empty_entry, existing
from tests.test_managed_connections import choose_connection

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

OUTAGES = [
    BaconError("unavailable"),
    BaconError("timeout"),
    BaconError("rate_limited", 120),
]


def _offered_fields(result) -> set[str]:
    return {str(key) for key in result["data_schema"].schema}


# ------------------------------------------- a cloud added to a local entry


@pytest.mark.parametrize("error", OUTAGES, ids=lambda error: error.category)
async def test_a_new_cloud_lists_the_gateways_while_the_additional_cloud_is_out(
    hass, backend, error
) -> None:
    entry = empty_entry(hass)
    backend.devices.side_effect = error
    result = await connect_dialog(hass, entry)
    assert result["step_id"] == "cloud_select"
    assert result["errors"] == {"base": "bacon_selection_unavailable"}
    assert _offered_fields(result) == {"gateway_ids"}
    flow = hass.config_entries.options._progress[result["flow_id"]]
    # The additional cloud's limit never pauses the heating cloud.
    assert flow._cloud_backoff.remaining == 0
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"gateway_ids": ["000123"]}
    )
    assert result["type"] == "create_entry"
    cloud = entry.data["default_cloud_connection_id"]
    selected = EntryConfiguration(entry, cloud).cloud_data()
    assert selected["gateway_ids"] == ["000123"]
    assert selected["bacon_device_ids"] == []


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (BaconError("rate_limited", 120), "cloud_rate_limited"),
        (BaconError("unavailable"), "cannot_connect"),
    ],
)
async def test_without_gateways_an_outage_of_the_additional_cloud_is_named(
    hass, backend, error, key
) -> None:
    entry = empty_entry(hass)
    backend.gateways.return_value = ()
    backend.devices.side_effect = error
    result = await connect_dialog(hass, entry)
    assert result["step_id"] == "cloud_retry"
    assert result["errors"] == {"base": key}


# ------------------------------------ the device search of an existing cloud


async def _discover(hass, entry, cloud):
    result = await choose_connection(hass, entry, cloud)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "connection_discover"}
    )


def _bacon_bindings(entry, cloud):
    return {
        binding["locator"]["value"]: entry.options["bindings"][key]["enabled"]
        for key, binding in entry.data["bindings"].items()
        if binding["connection_id"] == cloud and binding["adapter"] == "bacon"
    }


async def test_a_device_search_left_unsaved_searches_again_next_time(
    hass, backend
) -> None:
    entry, cloud, _ = existing(hass)
    before = (deepcopy(dict(entry.data)), deepcopy(dict(entry.options)))
    result = await _discover(hass, entry, cloud)
    assert result["step_id"] == "connection_discover"
    flow_id = result["flow_id"]
    flow = hass.config_entries.options._progress[flow_id]
    assert flow._selection_discovery is not None
    searched = backend.devices.await_count
    result = await hass.config_entries.options.async_configure(
        flow_id, {"gateway_ids": [], "back": True}
    )
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "connection"
    assert (dict(entry.data), dict(entry.options)) == before
    assert flow._selection_discovery is None
    result = await hass.config_entries.options.async_configure(
        flow_id, {"next_step_id": "connection_discover"}
    )
    assert result["step_id"] == "connection_discover"
    assert backend.devices.await_count == searched + 1
    hass.config_entries.options.async_abort(flow_id)


@pytest.mark.parametrize("error", [*OUTAGES, "paused"], ids=str)
async def test_the_device_search_keeps_the_selection_of_the_additional_cloud(
    hass, backend, error
) -> None:
    entry, cloud, _ = existing(hass)
    before = _bacon_bindings(entry, cloud)
    assert before == {"softener": True}
    if error == "paused":
        connection_bacon_backoff(hass, entry.entry_id, cloud).activate(900)
    else:
        backend.devices.side_effect = error
    result = await _discover(hass, entry, cloud)
    assert result["step_id"] == "connection_discover"
    assert result["errors"] == {"base": "bacon_selection_unavailable"}
    assert _offered_fields(result) == {"gateway_ids", "back"}
    if error == "paused":
        backend.devices.assert_not_awaited()  # its own pause sends nothing
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"gateway_ids": ["000123", "new-gateway"]}
    )
    assert result["step_id"] == "result_connection_saved"
    assert _bacon_bindings(entry, cloud) == before
    enabled = {
        binding["locator"]["value"]
        for key, binding in entry.data["bindings"].items()
        if binding["connection_id"] == cloud
        and binding["adapter"] == "pointt"
        and entry.options["bindings"][key]["enabled"]
    }
    assert enabled == {"000123", "new-gateway"}


async def test_a_search_without_gateways_names_the_limit_of_the_additional_cloud(
    hass, backend
) -> None:
    entry, cloud, _ = existing(hass)
    backend.gateways.return_value = ()
    backend.devices.side_effect = BaconError("rate_limited", 120)
    result = await _discover(hass, entry, cloud)
    assert result["step_id"] == "connection_discover_retry"
    assert result["errors"] == {"base": "cloud_rate_limited"}


@pytest.mark.parametrize("category", ["authentication", "account_changed"])
async def test_a_rejected_sign_in_of_the_additional_cloud_still_asks_again(
    hass, backend, category
) -> None:
    entry, cloud, _ = existing(hass)
    backend.devices.side_effect = BaconError(category)
    result = await _discover(hass, entry, cloud)
    assert result["step_id"] == "cloud_auth"
    assert result["errors"] == {"base": "invalid_auth"}


# --------------------------------- an iCom system set up without a cloud


GATEWAY = "101234567"


def _icom_snapshot(*, enabled=True):
    """An iCom system set up without a cloud (P16.1), from its real builder."""
    built = local_only_configuration(
        "owner_icom",
        IcomVerification(
            "",
            GATEWAY,
            GATEWAY,
            "127.0.0.1",
            80,
            "gateway-password",
            "private-password",
            0.0,
        ),
    )
    data, options = built.to_data(), built.to_options()
    for item in options["connections"].values():
        item["enabled"] = enabled
    return load_configuration(
        built.owner_id, data, options, minor_version=built.minor_version
    )


class _Reply:
    def __init__(self, value):
        self.document = {"value": value}


# A read the gateway never answers.
HANG = object()


class _Client:
    def __init__(self, values):
        self.values = values
        self.paths: list[str] = []
        self.first: list[bool] = []

    async def get(self, path, *, first=False):
        self.paths.append(path)
        self.first.append(first)
        value = self.values.get(path)
        if value is HANG:
            await asyncio.Event().wait()
        if isinstance(value, IcomError):
            raise value
        if value is None:
            raise IcomError(IcomProblem.NOT_FOUND)
        return _Reply(value)


class _Cloud:
    def __init__(self, values, *, error=None):
        self.values, self.error = values, error
        self.paths: list[str] = []

    async def get_resource(self, gateway, path):
        assert gateway == GATEWAY
        self.paths.append(path)
        if self.error is not None:
            raise self.error
        if path not in self.values:
            raise ResourceNotFound(path, 404)
        return SimpleNamespace(value=self.values[path])

    async def get_local_identity_evidence(self, gateway):  # never for iCom
        raise AssertionError("no system information for an iCom system")


SAME = {
    HARDWARE_PATH: "iCom_low_v1",
    FIRMWARE_PATH: "02.01.01",
    OUTDOOR_PATH: 7.5,
    PRESSURE_PATH: 1.6,
}


def _owner(hass, snapshot, client):
    owner = ManagedEntry.__new__(ManagedEntry)
    (binding_id,) = [
        key for key, b in snapshot.bindings.items() if b.adapter == "k40_local"
    ]
    source = SimpleNamespace(write_ready=lambda: client)
    owner.connections = SimpleNamespace(
        source_driver=lambda key: source if key == binding_id else None,
        management=SimpleNamespace(current=lambda: snapshot),
    )
    entry = SimpleNamespace(runtime_data=owner)
    hass.config_entries.async_get_entry = lambda entry_id: entry
    return owner, binding_id, source


async def _verify(hass, snapshot, cloud):
    return await verify_local_first_merges(
        hass, snapshot, {GATEWAY}, lambda: cloud, "new_cloud"
    )


@pytest.mark.parametrize(
    "cloud_values",
    [
        SAME,  # confirmed by the values
        {OUTDOOR_PATH: 7.0},  # too little to confirm, nothing contradicts
    ],
)
async def test_an_icom_system_without_a_cloud_joins_after_the_comparison(
    hass, cloud_values
) -> None:
    snapshot = _icom_snapshot()
    client = _Client(SAME)
    _, binding_id, _ = _owner(hass, snapshot, client)
    cloud = _Cloud(cloud_values)
    proofs = await _verify(hass, snapshot, cloud)
    (target_id,) = snapshot.targets
    proof = proofs[GATEWAY]
    assert (proof.target_id, proof.gateway_id, proof.binding_id) == (
        target_id,
        GATEWAY,
        binding_id,
    )
    # Only the paths the gateway answered are asked of the cloud.
    assert set(cloud.paths) == set(SAME)


async def test_a_contradicting_icom_system_never_joins(hass) -> None:
    snapshot = _icom_snapshot()
    _owner(hass, snapshot, _Client(SAME))
    cloud = _Cloud({**SAME, HARDWARE_PATH: "other", OUTDOOR_PATH: 30.0})
    with pytest.raises(ConfigurationError, match="cloud_local_first_conflict"):
        await _verify(hass, snapshot, cloud)


async def test_an_icom_system_whose_access_does_not_run_cannot_join(hass) -> None:
    snapshot = _icom_snapshot()
    _owner(hass, snapshot, None)  # paused, stopped or not recognised
    cloud = _Cloud(SAME)
    with pytest.raises(ConfigurationError, match="cloud_local_first_local_unavailable"):
        await _verify(hass, snapshot, cloud)
    assert not cloud.paths


@pytest.mark.parametrize("problem", [IcomProblem.CONNECT, IcomProblem.TIMEOUT])
async def test_an_icom_gateway_that_stops_answering_cannot_join(hass, problem) -> None:
    snapshot = _icom_snapshot()
    # #179: no answer to any value (one missing answer is left out).
    client = _Client({path: IcomError(problem) for path in FALLBACK_PATHS})
    _owner(hass, snapshot, client)
    cloud = _Cloud(SAME)
    with pytest.raises(
        ConfigurationError, match="cloud_local_first_local_unavailable"
    ) as raised:
        await _verify(hass, snapshot, cloud)
    assert raised.value.reason == "local_unreachable"
    assert client.paths == list(FALLBACK_PATHS) and not cloud.paths


# #179: an iCom gateway (MC110, slow under its system's view) answered some
# of the compared values busy (503) or not in time; the whole comparison was
# refused as "local access unavailable", although the access ran.
@pytest.mark.parametrize(
    "failure", [IcomError(IcomProblem.TIMEOUT), IcomError(IcomProblem.CONNECT)]
)
async def test_179_a_value_answered_late_is_left_out(hass, failure) -> None:
    snapshot = _icom_snapshot()
    client = _Client({**SAME, PRESSURE_PATH: failure, STARTS_PATH: failure})
    _owner(hass, snapshot, client)
    cloud = _Cloud(SAME)
    proofs = await _verify(hass, snapshot, cloud)
    assert set(proofs) == {GATEWAY}
    # Every value is asked once, none again; the cloud only for the answered.
    assert client.paths == list(FALLBACK_PATHS)
    assert set(cloud.paths) == {HARDWARE_PATH, FIRMWARE_PATH, OUTDOOR_PATH}


# RV095 m11: a busy answer (503/429) asks for a pause. The comparison read on
# (up to seven values, on every retry) and the running access never heard of
# it; now no further value is read, the access keeps the pause, and the
# values read before decide.
@pytest.mark.parametrize("status", [503, 429])
async def test_179_a_busy_gateway_is_not_asked_again(hass, status) -> None:
    snapshot = _icom_snapshot()
    busy = IcomError(IcomProblem.BUSY, status, 60.0)
    client = _Client({**SAME, PRESSURE_PATH: busy})
    _, _, source = _owner(hass, snapshot, client)
    counted: list[tuple[object, bool]] = []
    source.count_write_request = lambda error, *, reading: counted.append(
        (error, reading)
    )
    cloud = _Cloud(SAME)
    proofs = await _verify(hass, snapshot, cloud)
    assert set(proofs) == {GATEWAY}
    stop = FALLBACK_PATHS.index(PRESSURE_PATH) + 1
    assert client.paths == list(FALLBACK_PATHS[:stop])
    assert set(cloud.paths) == {HARDWARE_PATH, FIRMWARE_PATH, OUTDOOR_PATH}
    assert counted == [(busy, True)]


async def test_179_a_gateway_busy_at_once_asks_to_wait(hass) -> None:
    snapshot = _icom_snapshot()
    busy = IcomError(IcomProblem.BUSY, 503, 60.0)
    client = _Client({**SAME, HARDWARE_PATH: busy})
    _owner(hass, snapshot, client)
    cloud = _Cloud(SAME)
    with pytest.raises(
        ConfigurationError, match="cloud_local_first_local_busy"
    ) as raised:
        await _verify(hass, snapshot, cloud)
    assert raised.value.reason == "local_busy"
    assert client.paths == [HARDWARE_PATH] and not cloud.paths


async def test_179_an_access_asked_to_pause_meanwhile_reads_no_more(hass) -> None:
    # The system's view (or the access's own read) met a busy gateway during
    # the comparison: the access waits for its pause, so does the comparison.
    snapshot = _icom_snapshot()
    client = _Client(SAME)
    _, _, source = _owner(hass, snapshot, client)
    original = client.get

    async def get(path, *, first=False):
        reply = await original(path, first=first)
        if path == OUTDOOR_PATH:
            source.write_ready = lambda: None
        return reply

    client.get = get
    cloud = _Cloud(SAME)
    proofs = await _verify(hass, snapshot, cloud)
    assert set(proofs) == {GATEWAY}
    stop = FALLBACK_PATHS.index(OUTDOOR_PATH) + 1
    assert client.paths == list(FALLBACK_PATHS[:stop])


# RV095 (ICOMLOCAL nit): a gateway with no usable ID of its own is recognised
# only by these values; versions and type never differ within one model.
@pytest.mark.parametrize("method", ["entered", "unverified"])
async def test_179_a_gateway_without_its_own_id_needs_a_live_value(
    hass, method
) -> None:
    snapshot = _icom_snapshot()
    late = IcomError(IcomProblem.TIMEOUT)
    client = _Client(
        {**SAME, OUTDOOR_PATH: late, PRESSURE_PATH: late, STARTS_PATH: late}
    )
    _, _, source = _owner(hass, snapshot, client)
    source.access = SimpleNamespace(identity_method=method)
    cloud = _Cloud(SAME)
    with pytest.raises(
        ConfigurationError, match="cloud_local_first_local_busy"
    ) as raised:
        await _verify(hass, snapshot, cloud)
    assert raised.value.reason == "local_busy"
    assert not cloud.paths


# RV095B FX4: such a gateway is asked for its live values first. One that
# needs about a quarter of the comparison's time per answer (scaled here)
# reached only versions, brand and type before, and every retry ended busy.
@pytest.mark.parametrize("method", ["entered", "unverified"])
async def test_179_a_gateway_without_its_own_id_is_asked_for_live_values_first(
    hass, monkeypatch, method
) -> None:
    monkeypatch.setattr(local_identity, "ICOM_COMPARE_SECONDS", 0.4, raising=False)
    snapshot = _icom_snapshot()
    client = _Client({**SAME, STARTS_PATH: 5})
    original = client.get
    asked = []

    async def slow(path, *, first=False):
        asked.append(path)
        await asyncio.sleep(0.11)
        return await original(path, first=first)

    client.get = slow
    _, _, source = _owner(hass, snapshot, client)
    source.access = SimpleNamespace(identity_method=method)
    cloud = _Cloud({**SAME, STARTS_PATH: 5})
    proofs = await _verify(hass, snapshot, cloud)
    assert set(proofs) == {GATEWAY}
    # The order in which the values were asked for. I183: not the order of
    # the answers, of which a busy machine gets fewer within the 0.4 s.
    assert asked[:3] == [OUTDOOR_PATH, PRESSURE_PATH, STARTS_PATH]


@pytest.mark.parametrize(
    ("method", "values"),
    [
        # One live value read in time is enough.
        ("entered", {**SAME, PRESSURE_PATH: IcomError(IcomProblem.TIMEOUT)}),
        # A gateway that offers no live value at all: waiting changes nothing.
        ("entered", {HARDWARE_PATH: "iCom_low_v1", FIRMWARE_PATH: "02.01.01"}),
        # A gateway recognised by its own ID needs no live value.
        (
            "uuid",
            {
                **SAME,
                OUTDOOR_PATH: IcomError(IcomProblem.TIMEOUT),
                PRESSURE_PATH: IcomError(IcomProblem.TIMEOUT),
            },
        ),
    ],
)
async def test_179_when_static_values_are_enough(hass, method, values) -> None:
    snapshot = _icom_snapshot()
    _, _, source = _owner(hass, snapshot, _Client(values))
    source.access = SimpleNamespace(identity_method=method)
    proofs = await _verify(hass, snapshot, _Cloud(SAME))
    assert set(proofs) == {GATEWAY}


async def test_179_a_contradiction_still_refuses_with_values_left_out(hass) -> None:
    snapshot = _icom_snapshot()
    busy = IcomError(IcomProblem.BUSY, 503)
    _owner(hass, snapshot, _Client({**SAME, PRESSURE_PATH: busy}))
    cloud = _Cloud({**SAME, HARDWARE_PATH: "other", OUTDOOR_PATH: 30.0})
    with pytest.raises(ConfigurationError, match="cloud_local_first_conflict"):
        await _verify(hass, snapshot, cloud)


async def test_179_the_comparison_reads_before_the_waiting_reads(hass) -> None:
    # The system's view reads all the time through the same gateway queue:
    # the comparison the user waits for goes first, like the reads of a change.
    snapshot = _icom_snapshot()
    client = _Client(SAME)
    _owner(hass, snapshot, client)
    await _verify(hass, snapshot, _Cloud(SAME))
    assert client.first and all(client.first)


async def test_179_a_slow_gateway_joins_with_the_values_read_in_time(
    hass, monkeypatch
) -> None:
    monkeypatch.setattr(local_identity, "ICOM_COMPARE_SECONDS", 0.2, raising=False)
    snapshot = _icom_snapshot()
    client = _Client({**SAME, OUTDOOR_PATH: HANG})
    _owner(hass, snapshot, client)
    cloud = _Cloud(SAME)
    proofs = await _verify(hass, snapshot, cloud)
    assert set(proofs) == {GATEWAY}
    assert set(cloud.paths) == {HARDWARE_PATH, FIRMWARE_PATH}


async def test_179_a_gateway_answering_only_busy_asks_to_wait(hass) -> None:
    snapshot = _icom_snapshot()
    busy = IcomError(IcomProblem.BUSY, 503)
    client = _Client({**SAME, **dict.fromkeys(FALLBACK_PATHS, busy)})
    _owner(hass, snapshot, client)
    cloud = _Cloud(SAME)
    with pytest.raises(
        ConfigurationError, match="cloud_local_first_local_busy"
    ) as raised:
        await _verify(hass, snapshot, cloud)
    assert raised.value.reason == "local_busy"
    assert not cloud.paths


async def test_179_a_gateway_without_an_answer_in_time_cannot_join(
    hass, monkeypatch
) -> None:
    monkeypatch.setattr(local_identity, "ICOM_COMPARE_SECONDS", 0.2, raising=False)
    snapshot = _icom_snapshot()
    _owner(hass, snapshot, _Client({HARDWARE_PATH: HANG}))
    cloud = _Cloud(SAME)
    with pytest.raises(
        ConfigurationError, match="cloud_local_first_local_unavailable"
    ) as raised:
        await _verify(hass, snapshot, cloud)
    assert raised.value.reason == "local_unreachable"
    assert not cloud.paths


@pytest.mark.parametrize(
    ("problem", "reason"),
    [
        pytest.param(
            IcomProblem.UNDECRYPTABLE,
            "local_passwords_refused",
            id="undecryptable-local_passcodes_refused",
        ),
        (IcomProblem.INVALID_RESPONSE, "local_invalid_answer"),
    ],
)
async def test_179_an_answer_not_of_the_gateway_refuses_at_once(
    hass, problem, reason
) -> None:
    snapshot = _icom_snapshot()
    client = _Client({**SAME, FIRMWARE_PATH: IcomError(problem)})
    _owner(hass, snapshot, client)
    cloud = _Cloud(SAME)
    with pytest.raises(
        ConfigurationError, match="cloud_local_first_local_unavailable"
    ) as raised:
        await _verify(hass, snapshot, cloud)
    assert raised.value.reason == reason
    assert client.paths == [HARDWARE_PATH, FIRMWARE_PATH] and not cloud.paths


@pytest.mark.parametrize(
    ("block", "code"),
    [
        ("stopped", "cloud_local_first_local_unavailable"),
        ("paused", "cloud_local_first_local_unavailable"),
        # RV095: states that pass by themselves (shortly after a start of
        # Home Assistant, a pause asked for) ask to wait, not to set it up again.
        ("unconfirmed", "cloud_local_first_local_busy"),
        ("not_ready", "cloud_local_first_local_busy"),
        ("pausing", "cloud_local_first_local_busy"),
    ],
)
async def test_179_why_the_access_cannot_compare_is_kept(hass, block, code) -> None:
    snapshot = _icom_snapshot()
    _, _, source = _owner(hass, snapshot, None)
    source.write_block = lambda: block
    cloud = _Cloud(SAME)
    with pytest.raises(ConfigurationError) as raised:
        await _verify(hass, snapshot, cloud)
    assert str(raised.value) == code
    assert raised.value.reason == f"local_access_{block}"
    assert not cloud.paths


# RV095B FX4: the pause a busy gateway asked for (also the one a comparison
# began, m11) ends by itself: the next try within it asks to wait again, not
# to switch the access on or set it up again. A pause because the gateway
# stopped answering still names the access unavailable.
@pytest.mark.parametrize(
    ("pause", "code"),
    [
        ("rate_limited", "cloud_local_first_local_busy"),
        ("connection", "cloud_local_first_local_unavailable"),
        (None, "cloud_local_first_local_unavailable"),
    ],
)
async def test_179_a_pause_the_busy_gateway_asked_for_asks_to_wait(
    hass, pause, code
) -> None:
    snapshot = _icom_snapshot()
    _, _, source = _owner(hass, snapshot, None)
    source.write_block = lambda: "paused"
    source.pause_reason = pause
    cloud = _Cloud(SAME)
    with pytest.raises(ConfigurationError) as raised:
        await _verify(hass, snapshot, cloud)
    assert str(raised.value) == code
    assert raised.value.reason == "local_access_paused"
    assert not cloud.paths


async def test_179_a_switched_off_access_is_named_as_such(hass) -> None:
    snapshot = _icom_snapshot(enabled=False)
    _owner(hass, snapshot, _Client(SAME))
    with pytest.raises(ConfigurationError) as raised:
        await _verify(hass, snapshot, _Cloud(SAME))
    assert str(raised.value) == "cloud_local_first_local_unavailable"
    assert raised.value.reason == "local_access_off"


async def test_179_the_reason_is_noted_with_the_attempt(hass) -> None:
    from custom_components.bosch_buderus_heating.cloud_options_flow import (
        CloudOptionsFlow,
    )
    from custom_components.bosch_buderus_heating.local_identity import (
        LocalAccessRefused,
    )
    from custom_components.bosch_buderus_heating.local_setup_history import (
        cloud_sign_in_history,
    )

    error = LocalAccessRefused("local_busy", "cloud_local_first_local_busy")
    dialog = SimpleNamespace(
        _auth_checking=True,
        _auth_detail=None,
        hass=hass,
        _entry=SimpleNamespace(entry_id="entry"),
    )
    # In the sign-in dialog: the detail of the attempt it notes anyway.
    CloudOptionsFlow._note_comparison(dialog, "cloud_select", error)
    assert dialog._auth_detail == "local_busy"
    # On an existing cloud access: an attempt of its own.
    dialog._auth_checking = False
    CloudOptionsFlow._note_comparison(dialog, "connection_discover", error)
    (attempt,) = await cloud_sign_in_history(hass, "entry").async_attempts()
    assert (attempt["step"], attempt["error"], attempt.get("detail")) == (
        "connection_discover",
        "cloud_local_first_local_busy",
        "local_busy",
    )


async def test_a_cloud_limit_during_the_comparison_is_left_to_the_dialog(
    hass,
) -> None:
    snapshot = _icom_snapshot()
    _owner(hass, snapshot, _Client(SAME))
    with pytest.raises(RateLimited):
        await _verify(hass, snapshot, _Cloud(SAME, error=RateLimited(60)))


async def test_a_switched_off_icom_access_cannot_join(hass) -> None:
    snapshot = _icom_snapshot(enabled=False)
    _owner(hass, snapshot, _Client(SAME))
    with pytest.raises(ConfigurationError, match="cloud_local_first_local_unavailable"):
        await _verify(hass, snapshot, _Cloud(SAME))


def test_the_builder_joins_the_icom_system_with_its_proof(hass) -> None:
    from custom_components.bosch_buderus_heating.cloud_configuration import (
        LocalFirstProof,
        _merge_targets,
        target_fingerprint,
    )

    snapshot = _icom_snapshot()
    data, options = snapshot.to_data(), snapshot.to_options()
    (target_id,) = data["targets"]
    (binding_id,) = [
        key for key, b in data["bindings"].items() if b["adapter"] == "k40_local"
    ]
    proof = LocalFirstProof(
        snapshot.owner_id,
        target_id,
        GATEWAY,
        binding_id,
        target_fingerprint(data["targets"][target_id]),
    )
    _merge_targets(
        hass,
        snapshot.owner_id,
        data,
        options,
        "cloud-new",
        {GATEWAY},
        set(),
        "",
        None,
        proofs={GATEWAY: proof},
    )
    target = data["targets"][target_id]
    assert target["kind"] == "pointt_object"
    assert {"namespace": "pointt_gateway", "value": GATEWAY} in [
        {key: item[key] for key in ("namespace", "value")}
        for item in target["identities"]
    ]
    # The iCom access stays bound to the same system.
    assert data["bindings"][binding_id]["target_id"] == target_id
    assert "local_plant" not in options["targets"][target_id]


def test_the_k40_way_stays_for_a_k40_system(hass) -> None:
    from tests.test_local_first import local_first
    from tests.test_local_first_merge import stored

    data, options = stored(local_first)
    snapshot = load_configuration("owner", data, options)
    target = data["bindings"]["local"]["target_id"]
    assert local_identity._running_icom_source(None, snapshot, target) is None
