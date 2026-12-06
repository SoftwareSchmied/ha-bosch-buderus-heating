"""P85 (P83 B5): an iCom search on request asks every refused reading again.

X154 searched the circuits again and asked the paths the gateway did not
offer (absent, a week) at once, but a path missing only for now (X153, asked
again after up to an hour) and a reading of the list the gateway refused (P69,
asked again only after the next survey of the tree) kept waiting. Like a
recognition of the gateway after another device answered (_forget_refusals),
the search now asks them with the next turn of the access as well.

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
    shown_paths,
    source,
    until,
)
from tests.test_p69_icom_supplement_reads import (  # noqa: F401 - fixture
    PUMP,
    SWITCH,
    refused_by_cloud,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")

# Far beyond the few seconds the test waits after the search.
LATER = (60.0, 60.0, 60.0)


async def test_searching_again_asks_every_refused_reading_at_once(
    hass,
    gateway,  # noqa: F811
    fast,  # noqa: F811
    refused_by_cloud,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setattr(icom_source, "SEEN_NOT_FOUND_RETRY", LATER)
    monkeypatch.setattr(icom_supplements, "SEEN_NOT_FOUND_RETRY", LATER)
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: OUTDOOR in shown_paths(p))
        src = source(p)
        await until(hass, lambda: PUMP in src.supplement_readings())
        # The gateway refuses a reading of the list it never answered (P69).
        await until(hass, lambda: gateway.count(SWITCH) == 1)
        # A path and a reading of the list that gave values are refused now:
        # missing only for now (X153), asked again in a minute.
        gateway.path_status[OUTDOOR] = 404
        gateway.path_status[PUMP] = 404
        record = src._records[OUTDOOR]
        await until(hass, lambda: record.transient >= 1)
        await until(hass, lambda: src.supplements._items[PUMP].transient >= 1)
        await until(hass, lambda: src.rescan_state() == "ready")
        paths = (OUTDOOR, PUMP, SWITCH)
        counts = {path: gateway.count(path) for path in paths}

        assert src.rescan() == "planned"
        # All three with the next turn, not after a minute or the next survey.
        await until(
            hass,
            lambda: all(gateway.count(path) > counts[path] for path in paths),
            seconds=5,
        )

        # Answered again: the values are back at once.
        del gateway.path_status[OUTDOOR]
        del gateway.path_status[PUMP]
        await until(hass, lambda: src.rescan_state() == "ready")
        assert src.rescan() == "planned"
        await until(
            hass,
            lambda: (
                OUTDOOR in shown_paths(p)
                and record.transient == 0
                and src.supplements._items[PUMP].transient == 0
            ),
            seconds=5,
        )
        shown = {
            item["path"]: item for item in src.diagnostics()["local_supplements"]
        }
        assert shown[PUMP]["transient_not_found"] is None
        assert gateway.max_concurrent == 1
    finally:
        await p.runtime.close()
