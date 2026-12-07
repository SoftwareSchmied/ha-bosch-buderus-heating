"""P85 (follow-up to P83 B5): after another device answered at the address,
the readings of the list the gateway refused are asked again as well.

When a check finds that another device answers at the gateway's address
(every path refused, no answer decrypted), the access forgets the paths that
device refused (_forget_refusals): they are read again as soon as the gateway
is recognised again. The readings it reads for the cloud (P69) that were
refused stayed refused until the next daily survey of the tree. Now they are
asked again with the paths.

Real HTTP, real encryption, the real runtime and scheduler against the
simulated gateway; only the time scale is shorter. Every value is synthetic.
"""

from __future__ import annotations

import pytest

from tests.test_icom_source import (  # noqa: F401 - fixtures
    build,
    fast,
    gateway,
    source,
    state,
    until,
)
from tests.test_p69_icom_supplement_reads import (  # noqa: F401 - fixture
    PUMP,
    SWITCH,
    refused_by_cloud,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")


async def test_another_device_at_the_address_forgets_the_refused_readings(
    hass,
    gateway,  # noqa: F811
    fast,  # noqa: F811
    refused_by_cloud,  # noqa: F811
):
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        src = source(p)
        await until(hass, lambda: PUMP in src.supplement_readings())
        # The gateway refuses a reading of the list (P69): not asked again
        # until the next survey.
        # The count rises when the request arrives, before its answer is
        # handled: wait for the answer.
        await until(
            hass,
            lambda: (
                getattr(src.supplements._items.get(SWITCH), "absent", None)
                == "http_403"
            ),
        )
        assert gateway.count(SWITCH) == 1

        # The gateway is gone, another device answers at its address and
        # refuses every path; then the gateway is back.
        gateway.hang_next = 2
        await until(hass, lambda: src.pause_reason == "connection")
        gateway.status = 401
        await until(
            hass,
            lambda: (
                (src.diagnostics()["identity_check"] or {}).get("answer_decrypted")
                is False
            ),
            seconds=15,
        )
        assert src.supplements._items[SWITCH].absent is None
        gateway.status = None
        await until(hass, lambda: gateway.count(SWITCH) >= 2, seconds=20)
        # The gateway still refuses it: refused again until the next survey.
        await until(hass, lambda: src.supplements._items[SWITCH].absent == "http_403")
    finally:
        await p.runtime.close()
