"""Chaos: any content of a cloud answer, through the PointT client and the
readers of its answers (resources, bulk reads, gateways, recordings, faults,
firmware updates, the wallbox and the tariff hours).

The client reads through its real transport over a session without a
network. Every answer ends as a result or a PointT error; one broken reading
of a bulk read leaves the others.
"""

from __future__ import annotations

import contextlib
import json
import math
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating import tbso_hours, wallbox_history
from custom_components.bosch_buderus_heating.faults import parse_fault_resource
from custom_components.bosch_buderus_heating.pointt import (
    PointTClient,
    PointTError,
    Resource,
    RetryPolicy,
)
from custom_components.bosch_buderus_heating.pointt.json_answer import (
    MAX_DEPTH,
    JsonAnswerError,
    load_answer,
)
from custom_components.bosch_buderus_heating.recordings.measures import BY_KEY
from custom_components.bosch_buderus_heating.recordings.parse import parse_cloud
from tests.helpers.chaos_external import (
    JSON,
    KEYS,
    Answer,
    AnswerSession,
    bodies,
    json_text,
    mutated,
    nested,
)
from tests.helpers.icom_gateway import load_documents

pytestmark = pytest.mark.chaos

GATEWAY = "gateway-one"
ZONE = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 11, 13, 10, 0, tzinfo=UTC)
QUICK = RetryPolicy(attempts=2, base_delay=0.0, maximum_delay=0.0)
DOCUMENTS = [document for _path, document in sorted(load_documents()[0].items())]
RECORDING = {
    "type": "yRecording",
    "unitOfMeasure": "kWh",
    "recording": [{"y": 1.5, "c": 1}] * 24,
}
FAULTS = [{"ccd": 6249, "dcd": "", "fc": "12", "orig": "8", "dlv": "4"}]
FIRMWARE = [
    {
        "gatewayId": GATEWAY,
        "installedVersion": {"major": 1, "minor": 2, "patch": 3},
        "offeredUpdate": {"version": {"major": 1, "minor": 3, "patch": 0}},
    }
]
CHARGELOG = {
    "values": [{"start": "2026-11-12T10:00:00Z", "end": "2026-11-12T11:00:00Z"}]
}


def _client(answer: Answer | None = None, **kwargs: object) -> PointTClient:
    session = AnswerSession(lambda _method, _path, _body: answer or Answer())
    return PointTClient(session, "synthetic-access", retry_policy=QUICK, **kwargs)  # type: ignore[arg-type]


async def _read_resource(client: PointTClient) -> None:
    resource = await client.get_resource(GATEWAY, "/notifications")
    parse_fault_resource(resource, observed_at=NOW)


async def _read_recording(client: PointTClient) -> None:
    payload = await client.get_recording(
        GATEWAY,
        "/recordings/heatSources/total/energyMonitoring/outputProduced",
        "2026-11",
    )
    for interval in ("2026-11-13", "2026-11", "2026"):
        parse_cloud(payload, BY_KEY["total_heat"], interval, ZONE, NOW)


async def _read_wallbox(client: PointTClient) -> None:
    payload = await client.get_wallbox_history(
        GATEWAY, "chargelog", datetime(2026, 11, 1), datetime(2026, 11, 2)
    )
    for parse in (
        lambda: wallbox_history.parse_chargelog(payload, NOW),
        lambda: wallbox_history.charge_log_sessions(payload, ZONE),
        lambda: wallbox_history.parse_energyhistory(payload),
    ):
        with contextlib.suppress(PointTError):
            parse()


async def _read_tariff(client: PointTClient) -> None:
    payload = await client.get_tariff_hours(GATEWAY, 1, NOW.date())
    tbso_hours.parse_hours(payload)


READS = {
    "gateways": lambda client: client.get_gateways(),
    "gateway": lambda client: client.get_gateway(GATEWAY),
    "part_number": lambda client: client.get_part_number(GATEWAY),
    "resource": _read_resource,
    "recording": _read_recording,
    "firmware": lambda client: client.get_firmware_updates(GATEWAY),
    "wallbox": _read_wallbox,
    "tariff": _read_tariff,
}
SHAPES = st.sampled_from(
    [
        *DOCUMENTS,
        {"id": "/notifications", "values": FAULTS},
        [{"deviceId": GATEWAY, "deviceType": "k40", "firmwareVersion": "1"}],
        RECORDING,
        FIRMWARE,
        CHARGELOG,
    ]
).flatmap(mutated)


@given(call=st.sampled_from(sorted(READS)), body=bodies(SHAPES | JSON))
@example(call="recording", body=json_text({**RECORDING, "recording": [{"y": 10**400}]}))
@example(
    call="resource",
    body=json_text({"id": "/notifications", "values": [{"ccd": 10**400}]}),
)
async def test_any_cloud_answer_is_read_or_refused(call: str, body: bytes) -> None:
    with contextlib.suppress(PointTError):
        await READS[call](_client(Answer(body=body)))


PATHS = [document["id"] for document in DOCUMENTS[:6]]


def _bulk(payloads: dict[str, object]) -> list[dict[str, object]]:
    return [
        {
            "gatewayId": GATEWAY,
            "resourcePaths": [
                {
                    "resourcePath": path,
                    "serverStatus": 200,
                    "gatewayResponse": {"status": 200, "payload": payload},
                }
                for path, payload in payloads.items()
            ],
        }
    ]


def _finite(value: object) -> bool:
    """Whether the transport passes the value on (it refuses NaN and
    infinite numbers in a whole answer, like any number beyond a float)."""
    text = json.dumps(value)
    return (
        "NaN" not in text
        and "Infinity" not in text
        and all(math.isfinite(float(number)) for number in _numbers(value))
    )


def _numbers(value: object) -> list[int | float]:
    if isinstance(value, dict):
        return [n for item in value.values() for n in _numbers(item)]
    if isinstance(value, list):
        return [n for item in value for n in _numbers(item)]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [value] if abs(value) < 10**308 else [math.inf]
    return []


@given(
    broken=st.sampled_from(PATHS),
    item=st.sampled_from(DOCUMENTS[:6]).flatmap(mutated).filter(_finite),
)
async def test_one_broken_reading_of_a_bulk_read_leaves_the_others(
    broken: str, item: object
) -> None:
    documents = {document["id"]: document for document in DOCUMENTS[:6]}
    healthy = await _client(
        Answer(body=json_text(_bulk(documents)))
    ).get_resources_bulk(GATEWAY, PATHS)
    answer = _bulk({**documents, broken: item})
    results = await _client(Answer(body=json_text(answer))).get_resources_bulk(
        GATEWAY, PATHS
    )
    expected = {result.path: result.resource for result in healthy}
    others = {
        result.path: result.resource for result in results if result.path != broken
    }
    assert all(isinstance(resource, Resource) for resource in expected.values())
    assert others == {path: expected[path] for path in others}
    assert set(others) == set(PATHS) - {broken}


# --- the shared reader of answers ------------------------------------------

# JSON without NaN (NaN never equals itself); integers of any size.
PLAIN = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(min_value=-(10**400), max_value=10**400)
    | st.sampled_from([10**308, 10**309, -(10**309), 10**400, -(10**400)])
    | st.floats(allow_nan=False)
    | st.text(max_size=8),
    lambda children: (
        st.lists(children, max_size=4) | st.dictionaries(KEYS, children, max_size=4)
    ),
    max_leaves=20,
)


def _as_float_range(value: object) -> object:
    """What the reader makes of a value: an integer beyond a float is infinite."""
    if isinstance(value, dict):
        return {key: _as_float_range(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_as_float_range(item) for item in value]
    if isinstance(value, int) and not isinstance(value, bool):
        try:
            float(value)
        except OverflowError:
            return -math.inf if value < 0 else math.inf
    return value


@given(value=PLAIN)
def test_an_answer_reads_as_python_reads_json_within_the_float_range(
    value: object,
) -> None:
    text = json.dumps(value)
    assert load_answer(text) == _as_float_range(value)
    assert load_answer(text.encode()) == _as_float_range(value)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("9" * 5000, math.inf),
        ("-" + "9" * 5000, -math.inf),
        (str(10**400), math.inf),
        (str(-(10**400)), -math.inf),
        (str(10**308), 10**308),
        (str(-(10**308)), -(10**308)),
    ],
)
def test_an_integer_beyond_the_float_range_reads_as_infinite(
    text: str, expected: float
) -> None:
    value = load_answer(text)
    assert value == expected
    assert type(value) is type(expected)


def test_an_answer_nests_at_most_its_depth() -> None:
    assert load_answer(nested(MAX_DEPTH)) is not None
    with pytest.raises(JsonAnswerError, match="nested_too_deeply"):
        load_answer(nested(MAX_DEPTH + 1))
    assert load_answer(b'{"a": [1]}', max_depth=2) == {"a": [1]}
    with pytest.raises(JsonAnswerError, match="nested_too_deeply"):
        load_answer(b'{"a": [[1]]}', max_depth=2)
    with pytest.raises(JsonAnswerError, match="nested_too_deeply"):
        load_answer(b'{"a": {"b": {}}}', max_depth=2)
    with pytest.raises(JsonAnswerError, match="nested_too_deeply"):
        load_answer(nested(200_000, closed=False))


@pytest.mark.parametrize("text", [b"", b"{", b"\xff", b"[1,]", b"'a'"])
def test_a_text_that_is_no_json_is_an_invalid_answer(text: bytes) -> None:
    with pytest.raises(JsonAnswerError, match="invalid_json") as caught:
        load_answer(text)
    assert isinstance(caught.value, ValueError)


def test_control_characters_in_texts_only_where_allowed() -> None:
    assert load_answer('"a\x01b"', strict=False) == "a\x01b"
    with pytest.raises(JsonAnswerError, match="invalid_json"):
        load_answer('"a\x01b"')
