"""P85 (P83 B10): a path missing only for now that answers unusably.

X153: a path that gave a value and then answers 404 or 403 is missing only for
now, with a retry stage the diagnostics show (``transient_not_found``). When
the gateway then answered the path with a document the decoder cannot use,
the stage stayed: the diagnostics still showed the path as missing although
the gateway answered it, and a later 404 went on with the long retries. Now
such an answer ends the stage, for the access's own readings and for the
readings of the list it reads for the cloud (P69). A failed request (a
timeout, no connection) still keeps the stage: it says nothing about the path.

Real HTTP, real encryption, the real runtime and scheduler against the
simulated gateway; only the time scale is shorter. Every value is synthetic.
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating import icom_source, icom_supplements
from tests.test_icom_source import (  # noqa: F401 - fixtures
    OUTDOOR,
    build,
    fast,
    gateway,
    resource,
    shown_paths,
    source,
    until,
)
from tests.test_p69_icom_supplement_reads import (  # noqa: F401 - fixture
    PUMP,
    refused_by_cloud,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")

SOON = (0.3, 0.6, 1.2)
# A JSON object, but no document of the tree.
UNUSABLE = b'{"unexpected": 1}'


def _supplement(src, path):
    return next(
        item for item in src.diagnostics()["local_supplements"] if item["path"] == path
    )


async def test_an_unusable_answer_ends_the_retry_stage(
    hass,
    gateway,  # noqa: F811
    fast,  # noqa: F811
    refused_by_cloud,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setattr(icom_source, "SEEN_NOT_FOUND_RETRY", SOON)
    monkeypatch.setattr(icom_supplements, "SEEN_NOT_FOUND_RETRY", SOON)
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: OUTDOOR in shown_paths(p))
        src = source(p)
        await until(hass, lambda: PUMP in src.supplement_readings())
        record = src._records[OUTDOOR]
        item = src.supplements._items[PUMP]
        gateway.path_status[OUTDOOR] = 404
        gateway.path_status[PUMP] = 404
        await until(hass, lambda: record.transient >= 2 and item.transient >= 2)
        assert resource(src, OUTDOOR)["transient_not_found"]["stage"] >= 2

        # The gateway answers both paths again, but unusably.
        del gateway.path_status[OUTDOOR]
        del gateway.path_status[PUMP]
        gateway.path_plain[OUTDOOR] = UNUSABLE
        gateway.path_plain[PUMP] = UNUSABLE
        await until(
            hass,
            lambda: (
                record.problem == "local_decode_failed"
                and item.problem == "local_decode_failed"
            ),
        )
        assert record.transient == 0 and item.transient == 0
        assert resource(src, OUTDOOR)["transient_not_found"] is None
        assert resource(src, OUTDOOR)["problem"] == "local_decode_failed"
        assert _supplement(src, PUMP)["transient_not_found"] is None
        # Not taken for a path the gateway does not offer.
        assert not record.absent and item.absent is None

        # A later 404 starts the retries anew, at the first stage.
        attempts = gateway.count(OUTDOOR)
        del gateway.path_plain[OUTDOOR]
        gateway.path_status[OUTDOOR] = 404
        await until(hass, lambda: gateway.count(OUTDOOR) > attempts)
        await until(hass, lambda: record.transient == 1)
        assert round(record.due - record.last_attempt, 2) == SOON[0]
    finally:
        await p.runtime.close()


def test_a_failed_request_keeps_the_stage():
    """A failed request says nothing about the path: the stage stays and the
    path is asked again within a minute (as for a K30/K40 path, P83)."""
    readings = icom_supplements.SupplementReadings()
    readings.plan({PUMP: 60.0}, 0.0)
    item = readings._items[PUMP]
    item.seen = True
    readings.refused(PUMP, "http_404", 0.0)
    readings.failed(PUMP, "timeout", 10.0)
    assert item.transient == 1 and item.due == 10.0 + icom_supplements.RETRY
    readings.undecodable(PUMP, 20.0)
    assert item.transient == 0
