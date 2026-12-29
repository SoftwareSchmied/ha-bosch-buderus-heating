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
from datetime import UTC, datetime
from typing import Any, Final

from custom_components.bosch_buderus_heating.local_api.decoder import decode_resource
from custom_components.bosch_buderus_heating.local_api.models import ScalarValue
from custom_components.bosch_buderus_heating.local_probe import ProbePath
from custom_components.bosch_buderus_heating.local_read import ReadMetrics
from custom_components.bosch_buderus_heating.local_transport import (
    LocalProbeExchange,
)
from tests.test_local_identity import cloud_system
from tests.test_local_polling import success
from tests.test_local_probe import response

# Answers in the typed form of the interface for paths whose value is no
# number (OA-T1d task 4): the heat demand is a list of texts (arrayData) as
# the plant sends it; answered as the number 21 it became a measurement
# sensor the plant never has, a row of its own about an hour into the local
# plant view.
TYPED: Final[dict[str, dict[str, Any]]] = {
    "/heatSources/actualHeatDemand": {
        "type": "arrayData",
        "writeable": 0,
        "values": ["ch"],
        "allowedValues": ["", "ch", "dhw", "frost"],
    },
}
# The hot gas temperature of the first heat pump, a local single value the
# Open Web API delivers as well (its simulator answers 42.5 °C): the local
# plant of the harness offers it and reads it early (mode_harness, LOCAL_AFTER;
# OA-11b, the hand-over to the local access), with a value of its own, so a
# test sees which access a shown value came from.
HOT_GAS: Final = "/heatSources/hs1/refrigerant/hotGasTemp"
# Counts as the plant sends them: a number without a unit (task 3 of OA-11b:
# answered as 21 °C, a count of starts stored a unit the plant never sends,
# and at the hand-over its entry was set aside beside the app's sensor
# instead of staying with its entity ID). The recordings of a count are
# series of their own.


def unit_of(path: str) -> str | None:
    """The unit of the synthetic answer of a path: none for a count."""
    count = path.endswith("/numberOfStarts") and not path.startswith("/recordings/")
    return None if count else "C"


VALUES: Final[dict[str, float]] = {HOT_GAS: 41.5}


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
        now = self.monotonic()
        value = VALUES.get(request.path, 21)
        result = success(
            request,
            now,
            value=value,
            data=ScalarValue(
                value, unit_of(request.path), (), None, None, None, (), (), None, ()
            ),
            context=self.context.identity,
        )
        typed = TYPED.get(request.path)
        if typed is None:
            return result
        observation = decode_resource(
            request,
            json.dumps({"id": request.path, **typed}).encode(),
            context=self.context.identity,
            observed_at=datetime(2026, 11, 1, tzinfo=UTC),
            observed_monotonic=now,
        )
        return replace(result, observation=observation)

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
