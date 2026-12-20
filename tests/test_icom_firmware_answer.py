"""The firmware answer of an iCom gateway that no gateway decrypts.

Every surveyed iCom gateway answers ``/gateway/firmware`` with a body that
cannot be decrypted with its passwords, while all its other answers decrypt.
That answer is a fault of this one path: it never counts towards the stop of
the access for a wrong password (two undecryptable answers in a row). Two
undecryptable answers of other paths still stop it.

Real HTTP, real encryption, the real runtime and survey against a simulated
gateway (as in test_icom_tree_inventory_access); only the time scale is
shorter.
"""

from __future__ import annotations

import os

import pytest
from aiohttp import web

from custom_components.bosch_buderus_heating import icom_inventory, icom_source
from custom_components.bosch_buderus_heating.icom_client import IcomError, IcomProblem
from custom_components.bosch_buderus_heating.icom_crypto import encrypt
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from tests.helpers.icom_gateway import SimulatedIcomGateway
from tests.test_icom_source import (  # noqa: F401 - fixtures
    GATEWAY_PASSWORD,
    PRIVATE_PASSWORD,
    build,
    fast,
    source,
    state,
    until,
)

pytestmark = pytest.mark.usefixtures(
    "enable_custom_integrations", "socket_enabled", "local_passes_at_once"
)
FIRMWARE = "/gateway/firmware"
# Another path of the same directory that the survey reads.
LOGGING = "/gateway/logging"


class _Gateway(SimulatedIcomGateway):
    """Answers ``noisy`` with noise of another key, and the request right
    after it as well: two undecryptable answers in a row."""

    noisy: str = FIRMWARE

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        if request.path == self.noisy:
            self.requests.append(request.path)
            self.noise_next = 1
            return web.Response(body=encrypt(os.urandom(32), b"x" * 32))
        return await super()._handle(request)


@pytest.fixture
async def gateway():
    simulated = _Gateway(
        gateway_password=GATEWAY_PASSWORD, private_password=PRIVATE_PASSWORD
    )
    await simulated.start()
    yield simulated
    await simulated.stop()


@pytest.fixture
def soon(monkeypatch, fast):  # noqa: F811
    monkeypatch.setattr(icom_inventory, "START_DELAY", 0.0)
    monkeypatch.setattr(icom_source, "VIEW_QUIET", 0.0)


def _survey(p) -> dict:
    return source(p).diagnostics()["tree_inventory"]


def _ended(p) -> bool:
    driver = p.runtime.connection_driver("local")
    if driver is None or "local" not in driver.sources:
        return False
    report = _survey(p)
    return report["last_run"] is not None and not report["running"]


async def test_the_firmware_answer_never_stops_the_access(
    hass,
    gateway,
    soon,
) -> None:
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: _ended(p), seconds=30)
        assert gateway.count(FIRMWARE) >= 1
        assert state(p).condition is LocalCondition.READY
        assert state(p).problem is None
        assert _survey(p)["last_run"]["end_reason"] == "complete"
        shown = {item["path"]: item for item in _survey(p)["paths"]}
        assert shown[FIRMWARE]["result"] == "undecryptable"
    finally:
        await p.runtime.close()


async def test_two_other_undecryptable_answers_still_stop_the_access(
    hass,
    gateway,
    soon,
) -> None:
    gateway.noisy = LOGGING
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: state(p) and state(p).condition is LocalCondition.AUTH_REQUIRED,
            seconds=30,
        )
        assert state(p).problem == "auth_required"
    finally:
        await p.runtime.close()


def _bare() -> icom_source.IcomSource:
    """A source with only what the judgement of a failure reads."""
    driver = object.__new__(icom_source.IcomSource)
    driver._access = None
    driver._undecryptable = 0
    driver._reset_seen = False
    driver._failures_in_row = 0
    driver._path_failures_in_row = 0
    driver.published = []
    driver._publish = lambda condition, problem=None, **_: driver.published.append(
        condition
    )
    return driver


def test_a_system_view_reads_the_firmware_answer_as_a_fault_of_its_path() -> None:
    from custom_components.bosch_buderus_heating.icom_plant import _read_error
    from custom_components.bosch_buderus_heating.pointt.exceptions import (
        InvalidPayload,
        ServiceUnavailable,
    )

    error = IcomError(IcomProblem.UNDECRYPTABLE, 200)
    assert isinstance(_read_error(FIRMWARE, error), InvalidPayload)
    assert isinstance(_read_error(LOGGING, error), ServiceUnavailable)


@pytest.mark.parametrize(
    ("first", "second", "stopped"),
    [
        (FIRMWARE, FIRMWARE, False),
        (FIRMWARE, LOGGING, False),
        (LOGGING, FIRMWARE, False),
        (LOGGING, "/heatSources/flameStatus", True),
    ],
)
def test_only_answers_of_other_paths_count_for_the_stop(
    first: str, second: str, stopped: bool
) -> None:
    driver = _bare()
    error = IcomError(IcomProblem.UNDECRYPTABLE, 200)
    driver._failed(error, path=first)
    verdict = driver._failed(error, path=second)
    assert verdict.stop is stopped
    assert (LocalCondition.AUTH_REQUIRED in driver.published) is stopped
