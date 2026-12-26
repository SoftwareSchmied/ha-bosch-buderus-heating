"""Synthetic answers of the local interface of a K40/MX400 plant for a
running local access: the probe of the access and its read client
(package OA-T1c; shared by tests/helpers/mode_harness.py).

The answers come from the factories of the local tests
(tests/test_local_probe.response, tests/test_local_identity.cloud_system,
tests/test_local_polling.success), imported here once at the top, so a
helper that runs in the event loop imports nothing late.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from custom_components.bosch_buderus_heating.local_probe import ProbePath
from custom_components.bosch_buderus_heating.local_read import ReadMetrics
from custom_components.bosch_buderus_heating.local_transport import (
    LocalProbeExchange,
)
from tests.test_local_identity import cloud_system
from tests.test_local_polling import success
from tests.test_local_probe import response


def probe_exchange(context: Any, gateway_id: str) -> LocalProbeExchange:
    """The probe of a running access: every probe path answers, the system
    names the gateway and a local interface version."""
    system = {
        **cloud_system(),
        "id": ProbePath.SYSTEM.value,
        "timeStamp": "",
        "writeable": 0,
    }
    system["values"][0]["Ver"] = "1.0"
    return LocalProbeExchange(
        tuple(
            replace(
                response(path, context=context, gatewayId=gateway_id),
                body=json.dumps(system).encode(),
            )
            if path is ProbePath.SYSTEM
            else response(path, context=context)
            for path in ProbePath
        )
    )


class ReadClient:
    """The read client of a running access: every read answers a value."""

    metrics = ReadMetrics()
    reads: list[Any]
    monotonic: Callable[[], float]

    def __init__(self, context: Any, token: Any, pin: Any, **_kw: Any) -> None:
        self.context = context

    async def read(self, request: Any, **_options: Any) -> Any:
        self.reads.append(request)
        return success(request, self.monotonic(), context=self.context.identity)

    async def close(self) -> None:
        return None

    @classmethod
    def counting(cls, reads: list[Any], monotonic: Callable[[], float]) -> type:
        """A client class that records its reads in ``reads`` and stamps
        them with ``monotonic``."""
        return type(
            "CountingReadClient",
            (cls,),
            {"reads": reads, "monotonic": staticmethod(monotonic)},
        )
