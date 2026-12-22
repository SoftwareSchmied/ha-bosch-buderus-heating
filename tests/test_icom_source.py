"""A local iCom access with real cycles against a simulated gateway.

Real HTTP, real encryption, the real runtime and scheduler; only the time
scale is shortened (periods, pauses, timeouts) so the cycles run in seconds.
"""

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating import icom_client, icom_source
from custom_components.bosch_buderus_heating import managed_local as module
from custom_components.bosch_buderus_heating.connection_runtime import (
    ConnectionPhase,
    ConnectionRuntime,
)
from custom_components.bosch_buderus_heating.icom_access import icom_connection_data
from custom_components.bosch_buderus_heating.icom_identity import PROOF_PATHS
from custom_components.bosch_buderus_heating.icom_plan import UUID_PATH
from custom_components.bosch_buderus_heating.local_polling.inventory import Freshness
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.observations import pair_for_path
from tests.helpers.icom_gateway import SimulatedIcomGateway
from tests.test_connection_runtime import Harness, entry_for, settle

GATEWAY_PASSWORD = "abcd-efgh-ijkl-mnop"
PRIVATE_PASSWORD = "private-secret"
PERIOD = 0.5
PRESSURE = "/heatSources/systemPressure"
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")


@pytest.fixture
async def gateway():
    simulated = SimulatedIcomGateway(
        gateway_password=GATEWAY_PASSWORD, private_password=PRIVATE_PASSWORD
    )
    await simulated.start()
    yield simulated
    await simulated.stop()


@pytest.fixture
def fast(monkeypatch):
    """The time scale of the cycles; the logic stays the real one."""
    monkeypatch.setattr(icom_client, "REQUEST_GAP", 0.0)
    monkeypatch.setattr(icom_client, "REQUEST_TIMEOUT", 0.4)
    monkeypatch.setattr(icom_source, "PAUSES", (0.4, 0.8, 1.6))
    monkeypatch.setattr(icom_source, "IDLE_MAX", 0.05)
    monkeypatch.setattr(icom_source, "RETRY_SECONDS", 0.2)
    monkeypatch.setattr(icom_source.IcomSource, "period", lambda self, request: PERIOD)


def build(
    hass,
    gateway,
    *,
    password=PRIVATE_PASSWORD,
    local_id="000123",
    fingerprint=None,
    identity_method=None,
):
    entry, cloud, target = entry_for(hass)
    data = dict(entry.data)
    data["connections"] = dict(data["connections"])
    data["connections"]["local"] = {
        "kind": "k40_local",
        "auth_epoch": 0,
        "config_revision": 1,
        **icom_connection_data(
            host="127.0.0.1",
            port=gateway.port,
            gateway_password=GATEWAY_PASSWORD,
            private_password=password,
            gateway_id="000123",
            local_id=local_id,
            verified_at=1.0,
            fingerprint=fingerprint,
            identity_method=identity_method,
        ),
    }
    hass.config_entries.async_update_entry(entry, data=data, minor_version=2)
    harness = Harness()
    factory = module.LocalDriverFactory(hass, entry, lambda: runtime)
    runtime = ConnectionRuntime(
        hass,
        entry,
        {"singlekey_cloud": harness.factory, "k40_local": factory},
        sleep=harness.sleep,
    )
    return SimpleNamespace(entry=entry, runtime=runtime, cloud=cloud, target=target)


async def until(hass, predicate, *, seconds=8.0):
    async with asyncio.timeout(seconds):
        while not predicate():
            await settle(hass)
            await asyncio.sleep(0.02)


def contradict(monkeypatch):
    """The cloud's readings clearly contradict the simulated gateway's: the
    cloud has just read another version (X76: a reading older than the last
    recognition of the gateway is left out)."""
    from custom_components.bosch_buderus_heating import icom_setup
    from custom_components.bosch_buderus_heating.icom_identity import CloudReading

    monkeypatch.setattr(
        icom_setup,
        "readings_of",
        lambda *args, **kwargs: {
            "/gateway/versionFirmware": CloudReading("09.09.09", 0.0)
        },
    )


def agree(monkeypatch):
    """The cloud's readings agree with the simulated gateway's."""
    from custom_components.bosch_buderus_heating import icom_setup
    from tests.test_icom_setup import CLOUD

    monkeypatch.setattr(icom_setup, "readings_of", lambda *args, **kwargs: CLOUD)


def state(p):
    return p.runtime.local_state("local")


def source(p):
    return p.runtime.connection_driver("local").sources["local"]


def first_pass_done(p):
    records = source(p)._records if p.runtime.connection_driver("local") else {}
    return bool(records) and all(r.attempted for r in records.values())


@pytest.fixture
async def running(hass, gateway, fast):
    p = build(hass, gateway)
    p.runtime.start()
    await until(hass, lambda: state(p) and state(p).current_observations)
    await until(hass, lambda: first_pass_done(p))
    # Under load the first pass can end before every pair path was answered.
    await until(
        hass,
        lambda: (
            {"/heatSources/flameStatus", "/dhwCircuits/dhw1/actualTemp"}
            <= {item.request.path for item in state(p).current_observations}
        ),
    )
    yield p
    await p.runtime.close()


def conditions(p):
    return [item["condition"] for item in source(p).diagnostics()["condition_changes"]]


# ------------------------------------------------------------------ values


async def test_values_are_published_as_local_readings_of_the_pair_paths(
    hass, gateway, running
):
    p = running
    current = state(p)
    assert current.condition is LocalCondition.READY and current.identity_confirmed
    by_path = {item.request.path: item for item in current.current_observations}
    assert by_path["/system/sensors/temperatures/outdoor_t1"].data.value == 4.5
    assert by_path["/heatSources/flameStatus"].data.value == "on"
    assert by_path["/dhwCircuits/dhw1/actualTemp"].data.unit == "C"
    # The same context as the source state: no retagged late answer.
    assert all(item.context == current.context for item in current.last_observations)
    assert p.runtime.connection_phase("local") is ConnectionPhase.READY
    # A cloud-independent view: the cloud harness never published anything.
    assert state(p).problem is None


async def test_only_the_identity_the_directories_and_pair_paths_are_read(
    hass, gateway, running
):
    # P16.4: the error list is read too (a second fault source, no entity).
    allowed = {
        UUID_PATH,
        "/heatingCircuits",
        "/dhwCircuits",
        "/heatSources",
        "/notifications",
    }
    for path in set(gateway.requests) - allowed:
        assert pair_for_path(path) is not None, path
    assert not any(
        "holiday" in path or "switchPrograms" in path for path in gateway.requests
    )
    assert gateway.requests[0] == UUID_PATH
    # One request at a time, ever.
    assert gateway.max_concurrent == 1
    assert {h["User-Agent"] for h in gateway.headers_seen} == {icom_client.USER_AGENT}


async def test_circuits_come_from_the_directories_of_the_gateway(hass, gateway, fast):
    gateway.drop("/heatingCircuits")
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        await until(hass, lambda: len(source(p).diagnostics()["resources"]) > 20)
        assert not any(
            path.startswith("/heatingCircuits/") for path in gateway.requests
        )
        assert source(p).diagnostics()["circuits"]["hc"] == 0
        assert any(path.startswith("/dhwCircuits/dhw1/") for path in gateway.requests)
    finally:
        await p.runtime.close()


async def test_new_values_replace_old_ones_in_the_next_period(hass, gateway, running):
    p = running
    gateway.value("/system/sensors/temperatures/outdoor_t1", -7.5)

    def current():
        item = {o.request.path: o for o in state(p).current_observations}
        return item.get("/system/sensors/temperatures/outdoor_t1")

    await until(hass, lambda: current() is not None and current().data.value == -7.5)


async def test_paths_the_gateway_does_not_offer_are_asked_once_in_a_week(
    hass, gateway, running
):
    p = running
    await until(hass, lambda: len(source(p).diagnostics()["resources"]) > 35)
    missing = [item for item in source(p).diagnostics()["resources"] if item["absent"]]
    assert missing, "the fixture does not offer every pair path"
    await asyncio.sleep(3 * PERIOD)
    counts = [
        gateway.count(record.request.path)
        for record in source(p)._records.values()
        if record.absent
    ]
    assert counts and all(count == 1 for count in counts)
    assert all(
        record.due > icom_source.monotonic() + 6 * 86400
        for record in source(p)._records.values()
        if record.absent
    )
    # X153: a path that never gave a value is no path missing only for now.
    assert all(item["transient_not_found"] is None for item in missing)


def shown_paths(p):
    current = state(p)
    return {o.request.path for o in current.current_observations} if current else set()


def resource(src, path):
    return next(i for i in src.diagnostics()["resources"] if i["path"] == path)


async def test_a_path_that_gave_a_value_and_is_refused_is_asked_again_soon(
    hass, gateway, running, monkeypatch
):
    """X153 (#166): a path that gave a value in this run and then answers 404
    is missing only for now: asked again after 5 and 15 minutes, then hourly
    (here scaled), never after a week. Its last value stays until it expires;
    once it answers again the value is back at once."""
    monkeypatch.setattr(icom_source, "SEEN_NOT_FOUND_RETRY", (0.3, 0.6, 1.2))
    p = running
    src = source(p)
    await until(hass, lambda: OUTDOOR in shown_paths(p))
    record = src._records[OUTDOOR]
    gateway.path_status[OUTDOOR] = 404
    waits: dict[int, float] = {}
    kept: list[bool] = []

    def note():
        if record.transient and record.last_attempt is not None:
            # Noted once per stage, before the next read starts.
            waits.setdefault(
                record.transient, round(record.due - record.last_attempt, 2)
            )
            if record.transient == 1 and not kept:
                kept.append(src._view(record, icom_source.monotonic()).available)
        return record.transient >= 4

    await until(hass, note, seconds=10)
    assert [waits[stage] for stage in (1, 2, 3, 4)] == [0.3, 0.6, 1.2, 1.2]
    # The last value stayed until it expired (three periods).
    assert kept == [True]
    assert not record.absent
    item = resource(src, OUTDOOR)
    assert item["absent"] is False and item["problem"] == "not_found"
    assert item["transient_not_found"]["stage"] >= 4
    assert 0 <= item["transient_not_found"]["next_in_seconds"] <= 2
    await until(hass, lambda: OUTDOOR not in shown_paths(p), seconds=5)
    del gateway.path_status[OUTDOOR]
    await until(
        hass,
        lambda: OUTDOOR in shown_paths(p) and record.transient == 0,
        seconds=5,
    )
    item = resource(src, OUTDOOR)
    assert item["transient_not_found"] is None and item["problem"] is None


async def test_a_path_a_survey_answered_counts_as_one_that_gave_a_value(
    hass, gateway, running, monkeypatch
):
    """X153: a survey of the tree that answers a path waiting for a week (for
    example one refused right after a start) asks it again at once; a later
    404 of it is missing only for now."""
    p = running
    src = source(p)
    await until(hass, lambda: any(r.absent for r in src._records.values()))
    record = next(r for r in src._records.values() if r.absent)
    path = record.request.path
    monkeypatch.setattr(src.inventory, "results", lambda: {path: "ok"})
    src.inventory.completed += 1
    now = icom_source.monotonic()
    src._plan_supplements(now)
    assert not record.absent and record.seen and record.problem is None
    assert record.due <= now
    # The gateway still refuses it: missing only for now, not a week.
    await until(hass, lambda: record.transient >= 1, seconds=5)
    assert not record.absent
    assert record.due <= icom_source.monotonic() + 300


async def test_a_circuit_directory_that_listed_circuits_and_is_refused_keeps_them(
    hass, gateway, fast, monkeypatch
):
    """X153: a circuit directory that listed circuits and then answers 404 is
    missing only for now: its circuits and their readings stay, and the
    directory is asked again soon; a directory that never listed any still
    means no such circuits (test_circuits_come_from_the_directories...)."""
    monkeypatch.setattr(icom_source, "DISCOVERY_PERIOD", 0.3)
    p = build(hass, gateway)
    p.runtime.start()

    def circuit_read():
        return any(path.startswith("/heatingCircuits/hc1/") for path in shown_paths(p))

    try:
        await until(hass, circuit_read)
        src = source(p)
        gateway.path_status["/heatingCircuits"] = 404
        await until(
            hass,
            lambda: src.diagnostics()["circuit_directories_missing"] >= 2,
        )
        assert src._circuits["hc"]
        assert src.diagnostics()["circuits"]["hc"] >= 1
        assert any(path.startswith("/heatingCircuits/hc1/") for path in src._records)
        # Asked again within the steps, not after a day.
        monkeypatch.setattr(icom_source, "DISCOVERY_PERIOD", 86400.0)
        missing = src.diagnostics()["circuit_directories_missing"]
        await until(
            hass,
            lambda: src.diagnostics()["circuit_directories_missing"] > missing,
        )
        assert src._discovery_due <= icom_source.monotonic() + 3600
        monkeypatch.setattr(icom_source, "DISCOVERY_PERIOD", 0.3)
        del gateway.path_status["/heatingCircuits"]
        monkeypatch.setattr(src, "_discovery_due", 0.0)
        await until(hass, lambda: src.diagnostics()["circuit_directories_missing"] == 0)
        assert src._circuits["hc"] and circuit_read()
    finally:
        await p.runtime.close()


async def test_an_unusable_document_is_a_problem_of_its_path_only(hass, gateway, fast):
    gateway.documents["/heatSources/systemPressure"] = {
        "id": "/heatSources/systemPressure",
        "type": "floatValue",
        "value": "not a number",
        "writeable": 0,
        "unitOfMeasure": "bar",
    }
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        await until(hass, lambda: len(source(p).diagnostics()["resources"]) > 30)
        item = next(
            r
            for r in source(p).diagnostics()["resources"]
            if r["path"] == "/heatSources/systemPressure"
        )
        assert item["problem"] == "local_decode_failed" and not item["available"]
        paths = {o.request.path for o in state(p).current_observations}
        assert "/heatSources/systemPressure" not in paths
        assert "/system/sensors/temperatures/outdoor_t1" in paths
        assert state(p).condition is LocalCondition.READY
    finally:
        await p.runtime.close()


# --------------------------------------------------------------- identity


async def test_another_id_at_the_start_is_judged_by_the_values(
    hass, gateway, fast, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    # X17: how the own ID relates to the cloud's is not known for every
    # gateway; without a contradiction the access reads on (unverified here,
    # as the test cloud has no readings to compare).
    gateway.documents[UUID_PATH]["value"] = "999999"
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        assert state(p).condition is LocalCondition.READY
        assert source(p).diagnostics()["identity_check"] == {
            "uuid": {"kind": "text", "length": 6, "chars": "digits"},
            "uuid_matches_cloud": False,
            "values_verdict": "insufficient",
            "values_matching": 0,
            "values_read": 0,
            "method": "unverified",
            # The answer with the other ID decrypted with the passwords.
            "answer_decrypted": True,
        }
        assert "reading on: unverified" in caplog.text
        assert "999999" not in caplog.text and "000123" not in caplog.text
    finally:
        await p.runtime.close()


async def test_a_value_the_gateway_answers_unusably_is_left_out_of_the_identity_check(
    hass, gateway, fast, monkeypatch
):
    # Another own ID: the values decide. A server error for one of them only
    # leaves that value out; the others still decide, and the access reads on.
    agree(monkeypatch)
    gateway.documents[UUID_PATH]["value"] = "999999"
    gateway.path_status[OUTDOOR] = 500
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        assert state(p).condition is LocalCondition.READY
        check = source(p).diagnostics()["identity_check"]
        assert check["values_verdict"] != "contradiction"
        assert check["values_read"] >= 1
        assert source(p).diagnostics()["pauses"]["total"] == 0
    finally:
        await p.runtime.close()


async def test_a_clear_contradiction_pauses_before_any_value_is_read(
    hass, gateway, fast, monkeypatch
):
    contradict(monkeypatch)
    gateway.documents[UUID_PATH]["value"] = "999999"
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: (
                p.runtime.connection_driver("local") is not None
                and source(p).pause_reason == "identity_contradiction"
            ),
        )
        assert not state(p).identity_confirmed and not state(p).current_observations
        assert source(p).diagnostics()["identity_check"]["method"] is None
        # Not stopped: once the values agree again, it reads on.
        agree(monkeypatch)
        await until(
            hass, lambda: state(p).condition is LocalCondition.READY, seconds=20
        )
        assert source(p).diagnostics()["identity_check"]["method"] == "values"
    finally:
        await p.runtime.close()


async def test_a_gateway_exchanged_later_is_noticed_after_a_pause(
    hass, gateway, running, monkeypatch
):
    p = running
    contradict(monkeypatch)
    gateway.documents[UUID_PATH]["value"] = "424242"
    gateway.hang_next = 2  # two lost requests pause the access
    await until(hass, lambda: source(p).pause_reason == "connection")
    await until(
        hass,
        lambda: source(p).pause_reason == "identity_contradiction",
        seconds=15,
    )
    assert not state(p).identity_confirmed
    await until(hass, lambda: not state(p).current_observations, seconds=15)


# ------------------------------------------------ identity by a fingerprint

HARDWARE = "/gateway/versionHardware"
FIRMWARE = "/gateway/versionFirmware"


async def test_a_gateway_without_a_usable_id_is_recognised_by_its_fingerprint(
    hass, gateway, fast
):
    gateway.value(UUID_PATH, "-1")
    p = build(hass, gateway, fingerprint=(HARDWARE, "fixture-hw"))
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        assert state(p).condition is LocalCondition.READY
        assert state(p).identity_confirmed
        assert gateway.requests[0] == HARDWARE and UUID_PATH not in gateway.requests
        assert source(p).diagnostics()["identity_method"] == "values"
        assert (await source(p).test_connection())[0] == "ok"
    finally:
        await p.runtime.close()


async def test_a_changed_version_with_a_contradiction_pauses_before_any_value(
    hass, gateway, fast, monkeypatch
):
    contradict(monkeypatch)
    gateway.value(HARDWARE, "another-model")
    p = build(hass, gateway, fingerprint=(HARDWARE, "fixture-hw"))
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: (
                p.runtime.connection_driver("local") is not None
                and source(p).pause_reason == "identity_contradiction"
            ),
        )
        assert not state(p).identity_confirmed and not state(p).current_observations
        check = source(p).diagnostics()["identity_check"]
        assert check["fingerprint_matches"] is False and check["method"] is None
        assert "uuid" not in check
        assert (await source(p).test_connection())[0] == "other_gateway"
        assert state(p).problem != "local_identity_conflict"
    finally:
        await p.runtime.close()


async def test_a_firmware_update_renews_the_stored_version_and_reads_on(
    hass, gateway, fast, monkeypatch, caplog
):
    from custom_components.bosch_buderus_heating import icom_setup
    from custom_components.bosch_buderus_heating.icom_identity import CloudReading

    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(
        icom_setup,
        "readings_of",
        lambda *args, **kwargs: {
            FIRMWARE: CloudReading("01.02.03", 30.0),
            "/system/sensors/temperatures/outdoor_t1": CloudReading(5.0, 30.0),
        },
    )
    p = build(hass, gateway, fingerprint=(FIRMWARE, "00.99.00"))
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: (
                p.entry.data["connections"]["local"]["icom_access"]["fingerprint"]
                == {"path": FIRMWARE, "value": "01.02.03"}
            ),
            seconds=15,
        )
        # The access started once more with the renewed reading and reads on.
        await until(
            hass,
            lambda: (
                p.runtime.connection_driver("local") is not None
                and state(p)
                and state(p).condition is LocalCondition.READY
                and state(p).current_observations
            ),
            seconds=15,
        )
        assert p.entry.data["connections"]["local"]["icom_access"]["identity"] == (
            "values"
        )
        assert "the stored version reading was renewed" in caplog.text
        assert "01.02.03" not in caplog.text and "00.99.00" not in caplog.text
    finally:
        await p.runtime.close()


# The cloud read the version before the access recognised its gateway: a
# few minutes before, or at its discovery a day ago.
@pytest.mark.parametrize("age", [100.0, 86400.0])
async def test_a_firmware_update_while_running_is_no_other_gateway(
    hass, gateway, fast, monkeypatch, age
):
    # X76: the gateway gets a firmware update while the access runs. Its live
    # values still agree: it reads on and the stored version reading is
    # renewed.
    from custom_components.bosch_buderus_heating import icom_setup
    from custom_components.bosch_buderus_heating.icom_identity import CloudReading

    monkeypatch.setattr(
        icom_setup,
        "readings_of",
        lambda *args, **kwargs: {
            FIRMWARE: CloudReading("01.02.03", age),
            OUTDOOR: CloudReading(5.0, 30.0),
            PRESSURE: CloudReading(1.6, 30.0),
        },
    )
    p = build(
        hass, gateway, fingerprint=(FIRMWARE, "01.02.03"), identity_method="values"
    )
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: (
                state(p)
                and state(p).condition is LocalCondition.READY
                and state(p).current_observations
            ),
        )
        gateway.value(FIRMWARE, "01.03.00")
        monkeypatch.setattr(icom_source, "IDENTITY_PERIOD", 0.2)
        await until(
            hass,
            lambda: (
                p.entry.data["connections"]["local"]["icom_access"]["fingerprint"]
                == {"path": FIRMWARE, "value": "01.03.00"}
            ),
            seconds=15,
        )
        await until(
            hass,
            lambda: (
                p.runtime.connection_driver("local") is not None
                and state(p)
                and state(p).condition is LocalCondition.READY
                and state(p).current_observations
            ),
            seconds=15,
        )
        assert source(p).diagnostics()["pauses"]["total"] == 0
        assert "identity_contradiction" not in json.dumps(
            source(p).diagnostics()["condition_changes"]
        )
    finally:
        await p.runtime.close()


async def test_a_changed_version_with_too_little_agreement_reads_on_unverified(
    hass, gateway, fast, monkeypatch
):
    from custom_components.bosch_buderus_heating import icom_setup
    from custom_components.bosch_buderus_heating.icom_identity import CloudReading

    # The firmware agrees, but no live value: too little to renew anything.
    monkeypatch.setattr(
        icom_setup,
        "readings_of",
        lambda *args, **kwargs: {FIRMWARE: CloudReading("01.02.03", 30.0)},
    )
    p = build(hass, gateway, fingerprint=(FIRMWARE, "00.99.00"))
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        assert state(p).condition is LocalCondition.READY
        check = source(p).diagnostics()["identity_check"]
        assert check["method"] == "unverified" and "fingerprint_updated" not in check
        # Too little agreement renews nothing.
        stored = p.entry.data["connections"]["local"]["icom_access"]["fingerprint"]
        assert stored == {"path": FIRMWARE, "value": "00.99.00"}
        assert (await source(p).test_connection())[0] == "ok"
    finally:
        await p.runtime.close()


async def test_the_own_id_is_the_method_unless_a_fingerprint_was_stored(
    hass, gateway, running
):
    assert source(running).diagnostics()["identity_method"] == "uuid"


# --------------------------------------------------------------- password


async def test_a_wrong_passcode_stops_the_access_without_further_requests(
    hass, gateway, fast
):
    p = build(hass, gateway, password="wrong")
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: state(p) and state(p).condition is LocalCondition.AUTH_REQUIRED,
        )
        assert state(p).problem == "auth_required"
        assert p.runtime.connection_phase("local") is ConnectionPhase.READY
        await asyncio.sleep(1.2)
        # The second undecryptable answer ends it: no value is ever read.
        assert gateway.requests == [UUID_PATH, UUID_PATH]
        assert not state(p).current_observations
    finally:
        await p.runtime.close()


async def test_a_passcode_changed_later_stops_the_access(hass, gateway, running):
    p = running
    from custom_components.bosch_buderus_heating.icom_crypto import derive_key

    gateway.key = derive_key(GATEWAY_PASSWORD, "changed-meanwhile")
    await until(
        hass, lambda: state(p).condition is LocalCondition.AUTH_REQUIRED, seconds=15
    )
    assert state(p).problem == "auth_required"
    assert not state(p).current_observations
    count = len(gateway.requests)
    await asyncio.sleep(1.0)
    assert len(gateway.requests) == count


async def test_one_noisy_answer_does_not_stop_the_access(hass, gateway, running):
    p = running
    gateway.noise_next = 1
    await until(hass, lambda: gateway.noise_next == 0)
    await asyncio.sleep(1.5)
    assert state(p).condition is LocalCondition.READY
    assert state(p).problem is None


async def test_two_noisy_answers_in_a_row_are_a_wrong_passcode(hass, gateway, running):
    p = running
    gateway.noise_next = 2
    await until(
        hass, lambda: state(p).condition is LocalCondition.AUTH_REQUIRED, seconds=15
    )
    assert state(p).problem == "auth_required"


# ----------------------------------------------------------- hangs, pauses


async def test_a_single_lost_request_does_not_pause_the_access(hass, gateway, running):
    p = running
    gateway.hang_next = 1
    await until(hass, lambda: gateway.hang_next == 0)
    await asyncio.sleep(1.5)
    assert source(p).diagnostics()["pauses"]["total"] == 0
    assert state(p).condition is LocalCondition.READY


async def test_two_lost_requests_pause_everything_and_recovery_is_automatic(
    hass, gateway, running
):
    p = running
    gateway.hang = True
    await until(hass, lambda: source(p).pause_reason == "connection")
    assert state(p).condition is LocalCondition.PAUSED
    # The readings of a confirmed access stay current for the first pause.
    assert state(p).current_observations
    during = len(gateway.requests)
    await asyncio.sleep(0.3)
    assert len(gateway.requests) == during  # nothing is requested while paused
    gateway.hang = False
    await until(hass, lambda: state(p).condition is LocalCondition.READY)
    await until(hass, lambda: source(p).diagnostics()["pauses"]["in_a_row"] == 0)
    assert source(p).diagnostics()["pauses"]["total"] >= 1


async def test_a_longer_outage_withdraws_the_readings_and_pauses_grow(
    hass, gateway, running
):
    p = running
    gateway.hang = True
    await until(
        hass,
        lambda: source(p).diagnostics()["pauses"]["in_a_row"] >= 2,
        seconds=15,
    )
    assert state(p).condition is LocalCondition.UNAVAILABLE
    assert not state(p).current_observations
    assert state(p).last_observations  # kept for the status, not for supply
    gateway.hang = False
    await until(hass, lambda: state(p).condition is LocalCondition.READY, seconds=20)
    assert "paused" in conditions(p) and "unavailable" in conditions(p)


async def test_the_pause_after_an_overload_answer_keeps_the_retry_after(
    hass, gateway, running
):
    p = running
    gateway.status, gateway.retry_after = 503, "2"
    await until(hass, lambda: source(p).pause_reason == "rate_limited")
    assert source(p).pause_remaining() >= 1  # more than the first pause (0.4 s)
    gateway.status = None
    await until(hass, lambda: state(p).condition is LocalCondition.READY, seconds=10)


async def test_server_errors_count_like_lost_requests(hass, gateway, running):
    p = running
    gateway.status = 500
    await until(hass, lambda: source(p).pause_reason == "connection")
    gateway.status = None
    await until(hass, lambda: state(p).condition is LocalCondition.READY, seconds=10)


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ({"path_status": 500}, "http_error"),
        ({"path_plain": b"[1, 2, 3]"}, "unusable_answer"),
        (
            {"path_plain": b'{"id": "/heatSources/systemPressure", "va'},
            "unusable_answer",
        ),
        ({"path_raw": b""}, "empty_answer"),
    ],
)
async def test_an_unusable_answer_of_one_path_fails_only_this_path(
    hass, gateway, running, answer, code
):
    # A server error, a list, a cut-off text or an empty answer of one path:
    # the other paths read on, the access neither pauses nor asks for the
    # passwords again.
    p = running
    for attribute, value in answer.items():
        getattr(gateway, attribute)[PRESSURE] = value
    asked = gateway.count(PRESSURE)
    # More unusable answers of this path than pause the access in a row: the
    # usable answers of the other paths between them keep it reading.
    more = icom_source.PATH_FAILURES_BEFORE_PAUSE + 1
    await until(hass, lambda: gateway.count(PRESSURE) >= asked + more, seconds=15)
    gateway.value(OUTDOOR, -3.5)

    def outdoor():
        item = {o.request.path: o for o in state(p).current_observations}
        return item.get(OUTDOOR)

    await until(hass, lambda: outdoor() is not None and outdoor().data.value == -3.5)
    assert state(p).condition is LocalCondition.READY and state(p).problem is None
    diagnostics = source(p).diagnostics()
    assert diagnostics["pauses"]["total"] == 0
    assert diagnostics["failures_by_class"][code] >= 3
    item = next(r for r in diagnostics["resources"] if r["path"] == PRESSURE)
    assert item["problem"] == code
    # The path itself is asked again and reads on once it answers usably.
    for attribute in answer:
        getattr(gateway, attribute).pop(PRESSURE)

    def pressure_problem():
        return next(
            r["problem"]
            for r in source(p).diagnostics()["resources"]
            if r["path"] == PRESSURE
        )

    await until(hass, lambda: pressure_problem() is None)
    # Published with the end of the reading round.
    await until(
        hass,
        lambda: PRESSURE in {o.request.path for o in state(p).current_observations},
    )


async def test_unusable_answers_everywhere_pause_but_never_ask_for_the_passcodes(
    hass, gateway, running
):
    # Readable texts of this gateway that are no JSON object: the key fits,
    # so the passwords are not in question; nothing usable comes back, so
    # the access pauses and reads on when the gateway answers usably again.
    p = running
    gateway.plain = b"[1, 2, 3]"
    await until(hass, lambda: source(p).pause_reason is not None, seconds=15)
    await asyncio.sleep(1.0)
    assert state(p).condition is not LocalCondition.AUTH_REQUIRED
    assert state(p).problem != "auth_required"
    gateway.plain = None
    await until(hass, lambda: state(p).condition is LocalCondition.READY, seconds=15)


async def test_noise_after_unusable_answers_is_still_a_wrong_passcode(
    hass, gateway, running
):
    # The key check stays: noise of another key twice in a row stops the
    # access, whatever came before it.
    p = running
    gateway.path_plain[PRESSURE] = b"[1]"
    asked = gateway.count(PRESSURE)
    await until(hass, lambda: gateway.count(PRESSURE) >= asked + 1)
    gateway.path_plain.pop(PRESSURE)
    gateway.noise_next = 2
    await until(
        hass, lambda: state(p).condition is LocalCondition.AUTH_REQUIRED, seconds=15
    )
    assert state(p).problem == "auth_required"


async def test_an_unreachable_gateway_starts_with_pauses_and_connects_later(
    hass, gateway, fast
):
    await gateway.stop()
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(
            hass, lambda: state(p) and state(p).condition is LocalCondition.UNAVAILABLE
        )
        assert not state(p).identity_confirmed
        await gateway.start()
        # The port changed with the restart: the stored access still points to
        # the old one, so the access stays unavailable (and keeps pausing).
        await asyncio.sleep(1.0)
        assert state(p).condition is LocalCondition.UNAVAILABLE
        assert source(p).diagnostics()["pauses"]["total"] >= 1
    finally:
        await p.runtime.close()


async def test_readings_expire_when_no_answer_comes(hass, gateway, running):
    p = running
    await until(hass, lambda: len(source(p).diagnostics()["resources"]) > 30)
    gateway.status = 503
    gateway.retry_after = "30"
    await until(hass, lambda: not state(p).current_observations, seconds=12)
    assert state(p).last_observations
    assert all(
        view.freshness in (Freshness.EXPIRED, Freshness.UNCONFIRMED)
        or not view.available
        for view in state(p).resources
    )


# ----------------------------------------------------- interface and health


async def test_diagnostics_have_counts_and_codes_but_no_private_value_or_identifier(
    hass, gateway, running
):
    p = running
    await until(hass, lambda: len(source(p).diagnostics()["resources"]) > 30)
    text = json.dumps(source(p).diagnostics(), default=str)
    for secret in (
        GATEWAY_PASSWORD,
        GATEWAY_PASSWORD.replace("-", ""),
        PRIVATE_PASSWORD,
        "000123",
        "127.0.0.1",
        str(gateway.port),
    ):
        assert secret not in text
    data = source(p).diagnostics()
    assert data["protocol"] == "icom" and data["identity_confirmed"] is True
    metrics = data["request_metrics"]
    assert metrics["requests"] >= metrics["answered"] > 10
    assert metrics["requests"] > 30
    assert data["circuits"] == {"dhw": 1, "hc": 1, "hs": 1}
    assert all(
        "{" in item["path"] or item["path"].startswith("/")
        for item in data["resources"]
    )


async def test_refresh_reads_known_paths_again_soon(
    hass, gateway, running, monkeypatch
):
    p = running
    await until(hass, lambda: len(source(p).diagnostics()["resources"]) > 30)
    monkeypatch.setattr(icom_source.IcomSource, "period", lambda self, request: 3600)
    await asyncio.sleep(1.0)
    path = "/heatSources/flameStatus"
    before = gateway.count(path)
    assert source(p).refresh((path, "/not/a/known/path")) == 1
    await until(hass, lambda: gateway.count(path) > before)


async def test_refresh_does_nothing_while_the_access_is_paused(hass, gateway, running):
    p = running
    gateway.hang = True
    await until(hass, lambda: source(p).pause_reason == "connection")
    assert source(p).refresh(("/heatSources/flameStatus",)) == 0


async def test_searching_again_asks_the_paths_the_gateway_did_not_offer(
    hass, gateway, running
):
    # X154: a search on request searches the circuits again and asks the
    # paths the gateway did not offer at once, not only after a week.
    p = running
    await until(hass, lambda: len(source(p).diagnostics()["resources"]) > 35)
    await until(hass, lambda: source(p).rescan_state() == "ready")
    absent = [
        record.request.path for record in source(p)._records.values() if record.absent
    ]
    assert absent, "the fixture does not offer every pair path"
    counts = {path: gateway.count(path) for path in absent}
    directories = gateway.count("/heatingCircuits")
    assert source(p).rescan() == "planned"
    await until(
        hass,
        lambda: (
            all(gateway.count(path) > counts[path] for path in absent)
            and gateway.count("/heatingCircuits") > directories
        ),
    )
    # The search is over; nothing the gateway did not answer for is gone.
    await until(hass, lambda: source(p).rescan_state() == "ready")
    assert {record.request.path for record in source(p)._records.values()} >= set(
        absent
    )


async def test_searching_again_waits_while_the_access_is_paused(hass, gateway, running):
    p = running
    gateway.hang = True
    await until(hass, lambda: source(p).pause_reason == "connection")
    assert source(p).rescan_state() == "paused"
    assert source(p).rescan() == "paused"


async def test_the_connection_test_reads_the_identity_once(
    hass, gateway, running, monkeypatch
):
    p = running
    before = gateway.count(UUID_PATH)
    result, millis = await source(p).test_connection()
    assert result == "ok" and millis >= 0
    assert gateway.count(UUID_PATH) == before + 1
    gateway.documents[UUID_PATH]["value"] = "777777"
    # Another ID: the values decide, as at setup.
    assert (await source(p).test_connection())[0] == "ok"
    contradict(monkeypatch)
    assert (await source(p).test_connection())[0] == "other_gateway"
    gateway.status = 503
    assert (await source(p).test_connection())[0] == "paused"


async def test_closing_ends_the_requests_and_the_session(hass, gateway, running):
    p = running
    driver = source(p)
    await p.runtime.close()
    assert driver._session is None
    count = len(gateway.requests)
    await asyncio.sleep(0.8)
    assert len(gateway.requests) == count


# ------------------------------------------------------------- the pace


def bare_source(options):
    """A source with only what the pace rules read."""
    driver = object.__new__(icom_source.IcomSource)
    driver.connection = SimpleNamespace(identifier="local")
    driver.context = SimpleNamespace(
        runtime=SimpleNamespace(
            snapshot=SimpleNamespace(to_options=lambda: {"connections": options})
        )
    )
    return driver


@pytest.mark.parametrize(
    ("settings", "interval"),
    [
        ({}, 120),
        ({"local": {"enabled": True}}, 120),
        ({"local": {"local_interval": 60}}, 120),
        ({"local": {"local_interval": 120}}, 120),
        ({"local": {"local_interval": 300}}, 300),
        ({"local": {"local_interval": 900}}, 900),
        ({"local": {"local_interval": "300"}}, 120),
        ({"local": {"local_interval": True}}, 120),
    ],
)
def test_the_interval_is_never_below_two_minutes(settings, interval):
    assert bare_source(settings).interval() == interval


def test_every_reading_keeps_the_period_of_its_class_at_least_the_interval():
    from custom_components.bosch_buderus_heating.local_api.catalog import (
        request_for_path,
    )

    driver = bare_source({})
    periods = {
        path: driver.period(request_for_path(path))
        for path in (
            "/system/sensors/temperatures/outdoor_t1",
            "/heatingCircuits/hc1/maxFlowTemp",
            "/heatSources/numberOfStarts",
            "/gateway/versionHardware",
        )
    }
    assert periods == {
        "/system/sensors/temperatures/outdoor_t1": 120,
        "/heatingCircuits/hc1/maxFlowTemp": 300,
        "/heatSources/numberOfStarts": 900,
        "/gateway/versionHardware": 86400,
    }
    slower = bare_source({"local": {"local_interval": 600}})
    assert slower.period(request_for_path("/heatSources/flameStatus")) == 600


@pytest.mark.parametrize("tree", [True, False])
async def test_removing_the_cloud_connection_keeps_the_system_reading(
    hass, gateway, running, tree, monkeypatch
):
    # P16.1: the system stays, shown from its local readings; P16b.1: its
    # view reads everything through the access, which itself reads only the
    # gateway's ID (behind the switch, the paired readings as before).
    monkeypatch.setattr(icom_source, "LOCAL_PLANT_TREE", tree)
    p = running
    management = p.runtime.management
    management.remove(management.edit(p.cloud))
    await settle(hass)
    if tree:
        await until(hass, lambda: source(p).tree_mode())
        await until(hass, lambda: state(p).current_observations == ())
        assert state(p).condition is LocalCondition.READY
        # Its own readings are dropped at once, not only once they expire.
        assert source(p).diagnostics()["resources"] == []
        return
    await asyncio.sleep(0.3)
    count = len(gateway.requests)
    await until(hass, lambda: len(gateway.requests) > count)


async def test_without_a_cloud_or_a_local_plant_the_gateway_is_not_asked(
    hass, gateway, fast
):
    from copy import deepcopy

    p = build(hass, gateway)
    data, options = deepcopy(dict(p.entry.data)), deepcopy(dict(p.entry.options))
    for key, binding in list(data["bindings"].items()):
        if binding["target_id"] == p.target and binding["adapter"] == "pointt":
            del data["bindings"][key]
            del options["bindings"][key]
            options["targets"][p.target]["read_order"].remove(key)
    hass.config_entries.async_update_entry(p.entry, data=data, options=options)
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: (
                state(p) is not None
                and state(p).condition is LocalCondition.UNAVAILABLE
            ),
        )
        await asyncio.sleep(0.5)
        assert gateway.requests == []
        # P16b.1: without a system to show, no view reads through it either.
        assert not source(p).tree_mode()
        changes = source(p).diagnostics()["condition_changes"]
        assert any(item.get("reason") == "no_cloud_system" for item in changes)
    finally:
        await p.runtime.close()


# ------------------------------------------------ unusable ID, restart, session


async def test_a_contradiction_while_running_withdraws_the_values_at_once(
    hass, gateway, running, monkeypatch
):
    p = running
    assert state(p).condition is LocalCondition.READY
    contradict(monkeypatch)
    gateway.documents[UUID_PATH]["value"] = "424242"
    monkeypatch.setattr(icom_source, "IDENTITY_PERIOD", 0.2)
    await until(
        hass,
        lambda: source(p).pause_reason == "identity_contradiction",
        seconds=15,
    )
    # Not kept during the first pause, as a confirmed access's values would be.
    assert state(p).condition is LocalCondition.UNAVAILABLE
    assert not state(p).identity_confirmed


@pytest.mark.parametrize(
    ("unusable", "kind"), [("-1", "minus_one"), ("", "empty"), (None, "none")]
)
async def test_an_unusable_id_after_a_pause_keeps_the_access_reading(
    hass, gateway, running, unusable, kind
):
    p = running
    gateway.value(UUID_PATH, unusable)
    gateway.hang_next = 2  # two lost requests pause the access
    await until(hass, lambda: source(p).pause_reason == "connection")
    await until(
        hass,
        lambda: (
            (source(p).diagnostics()["identity_check"] or {}).get("method")
            == "unverified"
        ),
        seconds=15,
    )
    await until(hass, lambda: state(p).condition is LocalCondition.READY, seconds=15)
    assert source(p).diagnostics()["identity_check"]["uuid"]["kind"] == kind
    reasons = [item["reason"] for item in source(p).diagnostics()["condition_changes"]]
    assert "local_identity_conflict" not in reasons
    assert "identity_unavailable" not in reasons


@pytest.mark.parametrize("unusable", ["-1", "", "missing"])
async def test_an_unusable_id_at_the_start_never_stops_the_access(
    hass, gateway, fast, unusable
):
    if unusable == "missing":
        gateway.path_status[UUID_PATH] = 404
    else:
        gateway.value(UUID_PATH, unusable)
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        assert state(p).condition is LocalCondition.READY
        assert source(p).pause_reason is None
        assert (await source(p).test_connection())[0] == "ok"
    finally:
        await p.runtime.close()


@pytest.mark.parametrize("method", [None, "unverified"])
async def test_a_text_of_the_gateway_instead_of_its_id_keeps_the_access_reading(
    hass, gateway, fast, method
):
    """The ID path answers with a text of the gateway that is no JSON object:
    the passwords fit, only an ID is missing. Like a gateway without the ID
    path, the access reads on instead of pausing for its ID."""
    gateway.path_plain[UUID_PATH] = b'["not an object"]'
    p = build(hass, gateway, identity_method=method)
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        assert state(p).condition is LocalCondition.READY
        assert source(p).pause_reason is None
        diagnostics = source(p).diagnostics()
        assert diagnostics["identity_check"]["answer_decrypted"] is True
        reasons = [item["reason"] for item in diagnostics["condition_changes"]]
        assert "identity_unavailable" not in reasons
    finally:
        await p.runtime.close()


async def test_a_different_id_after_an_unusable_one_is_judged_by_the_values(
    hass, gateway, running, monkeypatch
):
    p = running
    gateway.value(UUID_PATH, "-1")
    gateway.hang_next = 2
    await until(hass, lambda: source(p).pause_reason == "connection")
    await until(
        hass,
        lambda: (
            (source(p).diagnostics()["identity_check"] or {}).get("method")
            == "unverified"
        ),
        seconds=15,
    )
    contradict(monkeypatch)
    gateway.value(UUID_PATH, "424242")
    gateway.hang_next = 2
    await until(
        hass,
        lambda: source(p).pause_reason == "identity_contradiction",
        seconds=20,
    )


async def test_another_device_at_the_address_is_never_taken_for_the_gateway(
    hass, gateway, running
):
    p = running
    gateway.hang_next = 2  # the gateway is gone: two lost requests pause
    await until(hass, lambda: source(p).pause_reason == "connection")
    src = source(p)
    searches = src.diagnostics()["address_search"]["searches"]
    # Another device got the address: it answers, but refuses every path.
    gateway.status = 401
    await until(
        hass,
        lambda: (
            (src.diagnostics()["identity_check"] or {}).get("answer_decrypted") is False
        ),
        seconds=15,
    )
    assert src.write_ready() is None
    assert not state(p).identity_confirmed
    await until(hass, lambda: src.pause_reason == "connection")
    assert state(p).condition is LocalCondition.UNAVAILABLE
    # The pause looks for the gateway at another address again.
    await until(
        hass, lambda: src.diagnostics()["address_search"]["searches"] > searches
    )
    # The gateway answers at its address again: the access reads on.
    gateway.status = None
    await until(hass, lambda: state(p).condition is LocalCondition.READY, seconds=15)
    assert state(p).identity_confirmed and src.write_ready() is not None


async def test_paths_refused_by_another_device_are_read_again_once_the_gateway_is_back(
    hass, gateway, fast, monkeypatch
):
    """Another device answers at the gateway's address while the access is
    ready (an address conflict): it refuses every path and every circuit
    directory. The hourly check finds no answer of the gateway and withdraws
    the readings. Once the gateway answers at its address again, its paths
    and circuits are read at once, not only after a week or a day."""
    monkeypatch.setattr(icom_source, "DISCOVERY_PERIOD", 0.3)
    p = build(hass, gateway)
    p.runtime.start()

    def shown():
        current = state(p)
        if current is None:
            return set()
        return {o.request.path for o in current.current_observations}

    def circuit_shown():
        return any(path.startswith("/heatingCircuits/hc1/") for path in shown())

    try:
        await until(hass, lambda: OUTDOOR in shown() and circuit_shown())
        src = source(p)
        gateway.status = 401
        await until(
            hass,
            lambda: (
                OUTDOOR in src._records
                and src._records[OUTDOOR].transient >= 1
                and src.diagnostics()["circuit_directories_missing"] >= 1
            ),
            seconds=10,
        )
        # X153: what gave a value before is missing only for now: the path is
        # asked again within minutes, not after a week, and the circuits of a
        # directory that listed them stay (with their readings).
        monkeypatch.setattr(icom_source, "DISCOVERY_PERIOD", 86400.0)
        missing = src.diagnostics()["circuit_directories_missing"]
        await until(
            hass,
            lambda: src.diagnostics()["circuit_directories_missing"] > missing,
            seconds=10,
        )
        assert src._discovery_due <= icom_source.monotonic() + 3600
        record = src._records[OUTDOOR]
        assert not record.absent
        assert record.due <= icom_source.monotonic() + 3600
        assert src._circuits.get("hc")
        monkeypatch.setattr(icom_source, "IDENTITY_PERIOD", 0.3)
        await until(hass, lambda: src.pause_reason == "connection", seconds=15)
        assert state(p).condition is LocalCondition.UNAVAILABLE
        # What the other device refused is not taken for the gateway's.
        assert not any(
            item["absent"] or item["transient_not_found"]
            for item in src.diagnostics()["resources"]
        )
        monkeypatch.setattr(icom_source, "IDENTITY_PERIOD", 3600.0)
        gateway.status = None
        await until(
            hass, lambda: state(p).condition is LocalCondition.READY, seconds=15
        )
        await until(hass, lambda: OUTDOOR in shown() and circuit_shown(), seconds=10)
    finally:
        await p.runtime.close()


@pytest.mark.parametrize("method", ["unverified", "uuid"])
async def test_without_the_id_path_another_answer_must_decrypt(
    hass, gateway, fast, monkeypatch, method
):
    gateway.path_status[UUID_PATH] = 404
    p = build(hass, gateway, identity_method=method)
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        assert state(p).condition is LocalCondition.READY
        check = source(p).diagnostics()["identity_check"]
        assert check["answer_decrypted"] is True
        # The first path every gateway answers was enough.
        assert gateway.count(PROOF_PATHS[0]) >= 1 and gateway.count("/system") == 0
        # Another device takes the address; the next check finds no answer
        # that decrypts.
        monkeypatch.setattr(icom_source, "IDENTITY_PERIOD", 0.2)
        gateway.status = 403
        await until(
            hass,
            lambda: source(p).pause_reason == "connection",
            seconds=15,
        )
        assert source(p).diagnostics()["identity_check"]["answer_decrypted"] is False
        assert source(p).write_ready() is None
        # Not the gateway: its readings are withdrawn at once, not kept
        # through a first pause as a confirmed access's would be.
        assert state(p).condition is LocalCondition.UNAVAILABLE
        assert not state(p).identity_confirmed
    finally:
        await p.runtime.close()


@pytest.mark.parametrize("answer", ["server_error", "empty", "partly_refused"])
async def test_a_busy_gateway_without_the_id_path_is_not_taken_for_another_device(
    hass, gateway, fast, monkeypatch, answer
):
    """No answer of a check decrypts, but not every path refused it (a
    server error, an empty answer): the gateway may only be busy. The access
    pauses for the identity with its readings kept and looks for no other
    address; it reads on once the gateway answers again."""
    gateway.path_status[UUID_PATH] = 404
    p = build(hass, gateway, identity_method="unverified")
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        assert state(p).condition is LocalCondition.READY
        src = source(p)
        searches = src.diagnostics()["address_search"]["searches"]
        monkeypatch.setattr(icom_source, "IDENTITY_PERIOD", 0.2)
        for path in PROOF_PATHS:
            if answer == "empty":
                gateway.path_raw[path] = b""
            else:
                gateway.path_status[path] = 500
        if answer == "partly_refused":
            gateway.path_status[PROOF_PATHS[0]] = 404
            gateway.path_status[PROOF_PATHS[2]] = 403
        await until(
            hass, lambda: src.pause_reason == "identity_unavailable", seconds=15
        )
        assert src.diagnostics()["identity_check"]["answer_decrypted"] is False
        # Not withdrawn as another device's readings would be.
        assert state(p).condition is LocalCondition.PAUSED
        assert state(p).identity_confirmed
        assert src.diagnostics()["address_search"]["searches"] == searches
        gateway.path_status = {UUID_PATH: 404}
        gateway.path_raw.clear()
        await until(
            hass,
            lambda: (
                state(p).condition is LocalCondition.READY
                and (src.diagnostics()["identity_check"] or {}).get("answer_decrypted")
                is True
            ),
            seconds=15,
        )
    finally:
        await p.runtime.close()


async def test_a_text_of_the_gateway_that_is_no_object_confirms_the_access(
    hass, gateway, fast, monkeypatch
):
    """An answer that decrypts with the passwords but is no JSON object still
    shows that the key fits: the check confirms the gateway."""
    gateway.path_status[UUID_PATH] = 404
    p = build(hass, gateway, identity_method="unverified")
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        src = source(p)
        monkeypatch.setattr(icom_source, "IDENTITY_PERIOD", 0.2)
        gateway.path_plain[PROOF_PATHS[0]] = b'["not an object"]'
        before = gateway.count(PROOF_PATHS[0])
        await until(
            hass,
            lambda: (
                gateway.count(PROOF_PATHS[0]) >= before + 2
                and (src.diagnostics()["identity_check"] or {}).get("answer_decrypted")
                is True
            ),
        )
        assert src.pause_reason is None
        assert state(p).condition is LocalCondition.READY
        # The first path was enough.
        assert gateway.count("/system") == 0
    finally:
        await p.runtime.close()


async def test_an_undecryptable_answer_instead_of_the_id_counts_for_the_passcodes(
    hass, gateway, fast
):
    # No ID path, and every other answer is undecryptable: the passwords
    # are wrong, so the access stops instead of searching for the gateway.
    gateway.path_status[UUID_PATH] = 404
    gateway.noise = True
    p = build(hass, gateway, identity_method="unverified")
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: (
                state(p) is not None
                and state(p).condition is LocalCondition.AUTH_REQUIRED
            ),
            seconds=15,
        )
    finally:
        await p.runtime.close()


async def test_one_undecryptable_answer_at_the_start_is_looked_at_again(
    hass, gateway, fast
):
    # The stored access was verified before (after a restart): one noisy
    # first answer is no reason to ask for the passwords again.
    gateway.noise_next = 1
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        assert "auth_required" not in conditions(p)
        assert state(p).condition is LocalCondition.READY
        assert source(p).diagnostics()["pauses"]["total"] >= 1
    finally:
        await p.runtime.close()


async def test_the_session_is_closed_without_a_session_warning(
    hass, gateway, fast, caplog, monkeypatch
):
    created = []
    real = icom_source.async_create_clientsession

    def spy(*args, **kwargs):
        created.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(icom_source, "async_create_clientsession", spy)
    p = build(hass, gateway)
    p.runtime.start()
    await until(hass, lambda: state(p) and state(p).current_observations)
    await p.runtime.close()
    assert "closes the Home Assistant aiohttp session" not in caplog.text
    # Our own session, ended by us (detached), never by the entry's cleanup.
    assert created == [{"auto_cleanup": False}]


async def test_a_missing_version_path_reads_on(hass, gateway, fast):
    gateway.path_status[HARDWARE] = 404
    p = build(hass, gateway, fingerprint=(HARDWARE, "fixture-hw"))
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        assert state(p).condition is LocalCondition.READY
        check = source(p).diagnostics()["identity_check"]
        assert check["fingerprint_matches"] is None
        assert check["method"] == "unverified"
    finally:
        await p.runtime.close()


def test_only_an_access_recognised_by_values_gets_a_renewed_version(hass, gateway):
    plain = build(hass, gateway)
    assert (
        plain.runtime.management.update_icom_fingerprint("local", (FIRMWARE, "x"))
        is None
    )
    assert "fingerprint" not in plain.entry.data["connections"]["local"]["icom_access"]
    assert (
        plain.runtime.management.update_icom_fingerprint("gone", (FIRMWARE, "x"))
        is None
    )
