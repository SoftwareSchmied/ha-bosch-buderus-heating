"""P84: a fault code text with more digits than int() reads is no group."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.bosch_buderus_heating import fault_texts
from custom_components.bosch_buderus_heating.faults import (
    FaultFamily,
    FaultSeverity,
    parse_fault_resource,
)
from custom_components.bosch_buderus_heating.pointt import Resource

NOW = datetime(2026, 12, 6, 6, 0, tzinfo=UTC)
LONG_CODE = "1" * 5000  # isdecimal(), but int() reads at most 4300 digits


def test_single_room_of_a_code_int_cannot_read_is_none() -> None:
    assert fault_texts.single_room(LONG_CODE) is None
    assert fault_texts.single_room("1351") is not None


@pytest.mark.parametrize("family", [FaultFamily.HOMECOM, FaultFamily.WATER_HEATER])
def test_a_long_fault_code_keeps_the_other_faults(family) -> None:
    resource = Resource(
        path="/notifications",
        values=({"ccd": LONG_CODE, "fc": "3"}, {"ccd": 1351, "fc": "3"}),  # type: ignore[arg-type]
        has_values=True,
    )
    parsed = parse_fault_resource(resource, observed_at=NOW, family=family)
    codes = {fault.code for fault in parsed.faults}
    assert "1351" in codes
    assert LONG_CODE in codes | {None} or parsed.invalid_entries == 1
    single = next(fault for fault in parsed.faults if fault.code == "1351")
    expected = (
        FaultSeverity.WARNING if family is FaultFamily.HOMECOM else FaultSeverity.FAULT
    )
    assert single.severity is expected
