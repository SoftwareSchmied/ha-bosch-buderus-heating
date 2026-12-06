"""P84: numbers written as texts no int() can read, in answers of the cloud.

``str.isdigit`` also accepts superscript digits and ``str.isdecimal`` any
length, but ``int()`` reads neither a superscript digit nor more than 4300
digits: such a text raised a ValueError where the readers mean "no value".
A status of a bulk item, the hour and the next page of the hourly energy
values, the name length of the holidays and the circuit count of the module
probes are read here from any text; one odd text never stops the read of the
rest.
"""

from __future__ import annotations

from datetime import UTC, timedelta

from hypothesis import example, given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating import holidays, module_probes, rrc_energy
from custom_components.bosch_buderus_heating.pointt.parsers import (
    parse_batch_response,
    parse_resource,
)
from custom_components.bosch_buderus_heating.rrc_energy import HistoryState
from tests.test_rrc_energy_history import (
    NEW_FIRMWARE,
    TODAY,
    Sink,
    Source,
    cycle,
    day_record,
    hours_of,
)

SUPERSCRIPT_TWO = chr(0xB2)
ARABIC_TWELVE = chr(0x661) + chr(0x662)
LONG_DIGITS = "1" * 5000
# Texts of numbers that int() reads differently from str.isdigit/isdecimal.
DIGIT_TEXTS = st.sampled_from(
    [
        SUPERSCRIPT_TWO,
        " " + SUPERSCRIPT_TWO + " ",
        chr(0x2460),  # circled digit one
        ARABIC_TWELVE,
        LONG_DIGITS,
        "0" * 4400 + "7",
        "200",
        " 7 ",
        "",
    ]
)
VALUES = DIGIT_TEXTS | st.text(max_size=6) | st.integers(-(2**70), 2**70) | st.none()
PATHS = ("/system/a", "/system/b")


def _bulk(status_of: dict[str, object]) -> list[object]:
    items = []
    for path in PATHS:
        item: dict[str, object] = {
            "resourcePath": path,
            "serverStatus": 200,
            "gatewayResponse": {"status": 200, "payload": {"id": path, "value": 1}},
        }
        if path in status_of:
            item["serverStatus"] = status_of[path]
        items.append(item)
    return [{"gatewayId": "g", "resourcePaths": items}]


@settings(max_examples=60, deadline=None)
@given(status=VALUES, where=st.sampled_from(("server", "gateway")))
@example(status=LONG_DIGITS, where="server")
@example(status=LONG_DIGITS, where="gateway")
def test_any_status_text_of_one_bulk_item_leaves_the_other(
    status: object, where: str
) -> None:
    payload = _bulk({"/system/a": status} if where == "server" else {})
    if where == "gateway":
        payload[0]["resourcePaths"][0]["gatewayResponse"]["status"] = status  # type: ignore[index]
    results = parse_batch_response(payload, gateway_id="g", requested_paths=PATHS)
    assert [result.path for result in results] == list(PATHS)
    assert results[1].ok
    assert results[1].resource is not None
    assert results[1].resource.value == 1


@settings(max_examples=60, deadline=None)
@given(value=VALUES)
@example(value=SUPERSCRIPT_TWO)
@example(value=LONG_DIGITS)
def test_the_hour_of_an_hourly_record_is_an_hour_or_none(value: object) -> None:
    hour = rrc_energy._hour(value)
    assert hour is None or 0 <= hour <= 23


@settings(max_examples=60, deadline=None)
@given(following=VALUES)
@example(following=SUPERSCRIPT_TWO)
@example(following=LONG_DIGITS)
def test_the_next_page_of_hourly_values_is_a_page_or_none(following: object) -> None:
    items, page = rrc_energy.hourly_page({"values": [{"h": 1}], "next": following})
    assert items == [{"h": 1}]
    assert page is None or page > 0


async def test_an_hour_no_int_reads_leaves_the_other_hours_of_the_page() -> None:
    day = TODAY - timedelta(days=1)
    hours = hours_of(day, 0.25)
    odd = dict(hours[5])  # type: ignore[arg-type]
    odd["h"] = SUPERSCRIPT_TWO
    source = Source([day_record(day, eCh=6.0)], page=10)
    source.hourly_answers = {None: ([*hours[:5], odd, *hours[6:]], None)}
    state, sink = HistoryState(), Sink()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    # The page is read; the day misses one hour, so it stays one daily row.
    assert state.hourly_pages == 1
    assert state.hourly_mismatches == 1
    assert sink.rows


@settings(max_examples=40, deadline=None)
@given(maximum=VALUES)
@example(maximum=LONG_DIGITS)
def test_any_name_length_of_the_holidays_leaves_their_periods(maximum: object) -> None:
    resources = {
        "/holidayMode/configuration": parse_resource(
            {
                "id": "/holidayMode/configuration",
                "value": {
                    "assignedTo": ["hc1"],
                    "name": {
                        "stringConfig": {
                            "codingType": "ASCII",
                            "charSet": "ASCII",
                            "maxLength": maximum,
                        }
                    },
                },
            }
        ),
    }
    state = holidays.parse_holiday_state(resources, fallback_timezone=UTC)
    assert state is not None


@settings(max_examples=60, deadline=None)
@given(value=VALUES)
@example(value=LONG_DIGITS)
@example(value=SUPERSCRIPT_TWO)
def test_the_circuit_count_of_the_module_probes_is_a_number_or_none(
    value: object,
) -> None:
    count = module_probes._count(value)
    assert count is None or isinstance(count, int)
