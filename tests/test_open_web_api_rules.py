"""OA-1: the rate limit headers, the error classes and the values of the
Open Web API (Plan 3.3, 3.12, 3.16), without a network.

Header examples follow the form measured in Phase 0 (small names, one line
each); all values are synthetic.
"""

from __future__ import annotations

import copy
import email.utils
import json
import logging

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from multidict import CIMultiDict

from custom_components.bosch_buderus_heating.cloud_http import (
    ErrorAnswer,
    ProblemDetails,
)
from custom_components.bosch_buderus_heating.open_web_api.errors import (
    BURST_DEFAULT_WAIT,
    CATEGORIES,
    MAX_BURST_WAIT,
    BurstLimited,
    RequestRejected,
    classify,
    entry_error,
    problem_category,
)
from custom_components.bosch_buderus_heating.open_web_api.headers import (
    MAX_PAUSE_SECONDS,
    bounded_pause,
    has_rate_headers,
    parse_rate_limits,
    retry_after,
)
from custom_components.bosch_buderus_heating.open_web_api.values import (
    LOW_FLOW_RAW,
    normalize_document,
    to_resource,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ApiKeyRejected,
    GatewayRateLimited,
    GatewayUnsupported,
    InvalidPayload,
    PathNotOffered,
    ProtocolError,
    RateLimited,
    ResourceError,
    ResourceForbidden,
    ServiceUnavailable,
    UnexpectedHttpStatus,
    WriteLimited,
    WriteRefused,
)
from tests.helpers.open_web_api_server import capture
from tests.test_local_api import read as read_locally

NOW = 1_800_000_000.0
RATE = '"default";a=999;w=87, "burst";a=9;w=1'
POLICY = '"default";q=1000;w=86400, "burst";q=10;w=1'
MEASURED = {"ratelimit": RATE, "ratelimit-policy": POLICY}


def answer(
    status: int,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    problem: ProblemDetails | None = None,
) -> ErrorAnswer:
    return ErrorAnswer(method, status, headers or {}, "/heatingCircuits/hc1/x", problem)


def rate(**rules: tuple[int, int]) -> dict[str, str]:
    text = ", ".join(f'"{name}";a={a};w={w}' for name, (a, w) in rules.items())
    return {"ratelimit": text, "ratelimit-policy": POLICY}


# ------------------------------------------------------------- headers
def test_the_measured_rate_limit_headers_are_read() -> None:
    """OA-U-03: the Phase 0 example (small names, one line each)."""
    limits = parse_rate_limits(MEASURED)
    assert limits is not None
    assert limits.rules["default"].available == 999
    assert limits.rules["default"].wait == 87
    assert limits.rules["burst"].available == 9
    assert limits.policies["default"].quota == 1000
    assert limits.policies["default"].window == 86400
    assert limits.policies["burst"].quota == 10
    assert limits.violated() == frozenset()
    assert has_rate_headers(MEASURED)


def test_order_alias_case_and_several_lines_read_alike() -> None:
    """OA-U-03: RFC 9651 members in any order, the alias r for a, any case
    of the names and several header lines read like the measured form."""
    expected = parse_rate_limits(MEASURED)
    variants = [
        {"RateLimit": RATE, "RateLimit-Policy": POLICY},
        {
            "ratelimit": '"burst";w=1;a=9, "default";w=87;r=999',
            "ratelimit-policy": '"burst";w=1;q=10, "default";w=86400;q=1000',
        },
        CIMultiDict(
            [
                ("RATELIMIT", '"default";a=999;w=87'),
                ("ratelimit", '"burst";a=9;w=1'),
                ("ratelimit-policy", POLICY),
            ]
        ),
        {
            "ratelimit": ['"default";a=999;w=87', '"burst";a=9;w=1'],
            "ratelimit-policy": POLICY,
        },
        {"ratelimit": RATE + ";t=87", "ratelimit-policy": POLICY},
    ]
    for headers in variants:
        found = parse_rate_limits(headers)
        assert found is not None
        assert {name: rule.available for name, rule in found.rules.items()} == {
            "default": 999,
            "burst": 9,
        }
        assert found.policies == expected.policies


def test_unusable_headers_give_none_and_never_raise() -> None:
    """OA-U-03: missing, broken or only unknown rules give None; a broken
    member falls away and the rest is kept."""
    for headers in (
        {},
        {"ratelimit": ""},
        {"ratelimit": "garbage"},
        {"ratelimit": '"default";a=x;w=1'},
        {"ratelimit": '"default";a=1;w=1, ' + "x" * 5000},
        {"ratelimit": "\x00\x01"},
        {"ratelimit": '"unclosed;a=1'},
        {"ratelimit-policy": POLICY},
        {"ratelimit": 12},
    ):
        assert parse_rate_limits(headers) is None
    kept = parse_rate_limits({"ratelimit": '"default";a=5;w=10, "burst";a=;w=1'})
    assert kept is not None and set(kept.rules) == {"default"}
    assert has_rate_headers({"RateLimit": "garbage"})
    assert not has_rate_headers({"retry-after": "5"})


@settings(max_examples=200, deadline=None)
@given(st.text(max_size=300), st.text(max_size=120))
def test_the_header_parser_is_total(rule: str, policy: str) -> None:
    """OA-U-03: any text gives limits or None, never an exception."""
    found = parse_rate_limits({"ratelimit": rule, "ratelimit-policy": policy})
    assert found is None or found.rules


def test_retry_after_gives_a_bounded_pause() -> None:
    """OA-U-04: seconds, an HTTP date, missing, nonsense and more than a day
    end in a bounded pause."""
    in_ten = email.utils.formatdate(NOW + 10, usegmt=True)
    assert retry_after({"Retry-After": "30"}, now=NOW) == 30
    assert retry_after({"retry-after": in_ten}, now=NOW) == pytest.approx(10, abs=1)
    assert retry_after({}, now=NOW) is None
    assert retry_after({"retry-after": "soon"}, now=NOW) is None
    assert retry_after({"retry-after": "-5"}, now=NOW) in (None, 0)
    huge = retry_after({"retry-after": "9999999"}, now=NOW)
    assert bounded_pause(huge, default=60) == MAX_PAUSE_SECONDS
    assert bounded_pause(None, default=60) == 60
    assert bounded_pause(0.2, default=60) == 1
    assert bounded_pause(float("nan"), default=60) == 60
    assert bounded_pause(float("inf"), default=60) == 60


# ------------------------------------------------------------- errors
def test_a_problem_body_becomes_a_class_and_never_a_text() -> None:
    """OA-U-02: the class of an error comes from method and status; of a
    problem body only the fixed category stays, never detail or title."""
    problem = ProblemDetails(404, "about:blank", "0" * 32)
    error = classify(answer(404, problem=problem), now=NOW)
    assert isinstance(error, PathNotOffered)
    assert problem_category(404) == "not_found"
    text = str(error) + repr(error.args)
    assert "0" * 32 not in text and "about:blank" not in text
    for status in (
        400,
        401,
        403,
        404,
        405,
        409,
        413,
        415,
        422,
        429,
        500,
        502,
        504,
        599,
        302,
    ):
        assert problem_category(status) in CATEGORIES
    assert {name for name in ProblemDetails.__dataclass_fields__} == {
        "status",
        "problem_type",
        "request_id",
    }


ERROR_TABLE = [
    (400, "GET", RequestRejected),
    (405, "PUT", RequestRejected),
    (413, "PUT", RequestRejected),
    (415, "PUT", RequestRejected),
    (401, "GET", ApiKeyRejected),
    (401, "PUT", ApiKeyRejected),
    (403, "GET", ResourceForbidden),
    (403, "PUT", WriteRefused),
    (404, "GET", PathNotOffered),
    (404, "PUT", PathNotOffered),
    (422, "GET", GatewayUnsupported),
    (422, "PUT", WriteRefused),
    (500, "GET", ServiceUnavailable),
    (503, "PUT", ServiceUnavailable),
    (504, "GET", ServiceUnavailable),
    (409, "GET", UnexpectedHttpStatus),
]


@pytest.mark.parametrize(
    ("status", "method", "expected"),
    ERROR_TABLE,
    ids=[f"{status}-{method}" for status, method, _cls in ERROR_TABLE],
)
def test_the_error_table_of_plan_3_12(status: int, method: str, expected: type) -> None:
    """OA-U-02 (Plan 3.12): every status and method has its class; the
    existing catchers handle each (RequestRejected is a ProtocolError)."""
    error = classify(answer(status, method), now=NOW)
    assert type(error) is expected
    if status == 403 and method == "PUT":
        assert not isinstance(error, WriteLimited) and error.status == 403
    if expected is RequestRejected:
        assert isinstance(error, ProtocolError) and error.status == status
    if expected is ApiKeyRejected:
        assert error.category == "invalid"
        assert classify(answer(401), now=NOW, key_expired=True).category == "expired"


def test_the_order_of_a_429() -> None:
    """OA-U-02 (Plan 3.12, order of a 429): write, default, burst only, a
    header without a rule, no header; the longest wait of the broken rules."""
    write = classify(answer(429, "PUT", rate(default=(5, 80), write=(0, 300))), now=NOW)
    assert type(write) is WriteLimited and write.until == NOW + 300
    read_write = classify(
        answer(429, "GET", rate(default=(0, 80), write=(0, 300))), now=NOW
    )
    assert type(read_write) is GatewayRateLimited and read_write.retry_after == 300
    default = classify(answer(429, "PUT", rate(default=(0, 87), burst=(9, 1))), now=NOW)
    assert type(default) is GatewayRateLimited and default.retry_after == 87
    both = classify(answer(429, "GET", rate(default=(0, 87), burst=(0, 1))), now=NOW)
    assert type(both) is GatewayRateLimited and both.retry_after == 87
    burst = classify(answer(429, "PUT", rate(default=(5, 87), burst=(0, 1))), now=NOW)
    assert type(burst) is BurstLimited and burst.retry_after == 1
    asked = classify(
        answer(429, "GET", {**rate(default=(5, 87), burst=(0, 1)), "retry-after": "3"}),
        now=NOW,
    )
    assert type(asked) is BurstLimited and asked.retry_after == 3
    unclear = classify(answer(429, "GET", {"ratelimit": "garbage"}), now=NOW)
    assert type(unclear) is GatewayRateLimited
    none_broken = classify(answer(429, "GET", MEASURED), now=NOW)
    assert type(none_broken) is GatewayRateLimited
    edge = classify(answer(429, "GET", {"retry-after": "120"}), now=NOW)
    assert type(edge) is RateLimited and edge.retry_after == 120
    bare = classify(answer(429), now=NOW)
    assert type(bare) is RateLimited and bare.retry_after is None
    huge = classify(answer(429, "GET", rate(default=(0, 999_999))), now=NOW)
    assert huge.retry_after == MAX_PAUSE_SECONDS
    assert BURST_DEFAULT_WAIT == 1.0
    assert isinstance(burst, RateLimited)  # an old catcher would pause too


def test_a_long_burst_wait_pauses_the_gateway_instead() -> None:
    """OA-U-02 (Plan 3.12, F-11): the client sleeps for a burst 429 at most
    MAX_BURST_WAIT; a longer wait from Retry-After or w is a pause of the
    gateway without a repetition."""
    assert MAX_BURST_WAIT == 10.0
    burst_only = rate(default=(5, 87), burst=(0, 1))
    asked = classify(answer(429, "PUT", {**burst_only, "retry-after": "3600"}), now=NOW)
    assert type(asked) is GatewayRateLimited and asked.retry_after == 3600
    long_w = classify(answer(429, "GET", rate(default=(5, 87), burst=(0, 30))), now=NOW)
    assert type(long_w) is GatewayRateLimited and long_w.retry_after == 30
    edge = classify(answer(429, "GET", {**burst_only, "retry-after": "10"}), now=NOW)
    assert type(edge) is BurstLimited and edge.retry_after == MAX_BURST_WAIT


def test_an_entry_status_is_an_error_of_its_path() -> None:
    """OA-U-06 (entry part): a statusCode entry of a bulk answer is an
    error of its path, never a reading."""
    assert type(entry_error("/a", 404)) is PathNotOffered
    assert type(entry_error("/a", 403)) is ResourceForbidden
    other = entry_error("/a", 500)
    assert type(other) is ResourceError and other.path == "/a" and other.status == 500


# ------------------------------------------------------------- values
def documents() -> dict[str, dict[str, object]]:
    return {item["id"]: copy.deepcopy(item) for item in capture()["resources"]}


def test_values_and_units_read_like_the_local_decoder() -> None:
    """OA-U-10: the documents of the Open Web API give the values and units
    the local decoder gives for the same document; units stay as reported
    (C, mins: the existing normalization applies later)."""
    compared = 0
    for path, document in documents().items():
        if document.get("type") not in ("floatValue", "integerValue", "emonValue"):
            continue
        try:
            local = read_locally(document).data
        except Exception:
            continue
        resource = to_resource(document, path=path)
        assert resource.metadata.unit == local.unit, path
        local_value = getattr(local, "value", None)
        if local_value is not None:
            assert resource.value == pytest.approx(float(local_value)), path
        compared += 1
    assert compared >= 6
    units = {
        path: to_resource(doc, path=path).metadata.unit
        for path, doc in documents().items()
    }
    assert units["/heatingCircuits/hc1/manualRoomSetpoint"] == "C"
    assert units["/dhwCircuits/dhw1/chargeDuration"] == "mins"
    assert units["/heatSources/hs1/workingTime"] == "s"
    assert units["/heatSources/emon/totalConsumption"] == "kWh"


def test_state_limits_and_low_flow_are_never_a_reading() -> None:
    """OA-U-10: the state limits (open, short, invalid) and 65535 of a
    pumpVolumeFlow are error values; a normal flow stays a reading."""
    docs = documents()
    outdoor = to_resource(docs["/system/sensors/temperatures/outdoor_t1"])
    assert set(outdoor.metadata.numeric_error_values) == {-32768, 32767}
    pressure = to_resource(docs["/heatSources/systemPressure"])
    assert pressure.metadata.numeric_error_values == (255,)
    flow = docs["/heatSources/hs1/pumpVolumeFlow"]
    assert flow["value"] == LOW_FLOW_RAW
    low = to_resource(flow)
    assert LOW_FLOW_RAW in low.metadata.below_range_values
    assert LOW_FLOW_RAW in low.metadata.numeric_error_values
    bare = {key: value for key, value in flow.items() if key != "state"}
    assert LOW_FLOW_RAW in to_resource(bare).metadata.below_range_values
    normal = to_resource({**flow, "value": 840})
    assert normal.value == 840 and 840 not in normal.metadata.numeric_error_values
    marked = normalize_document({**flow, "state": [{"lowflow": LOW_FLOW_RAW}]})
    assert marked["state"] == [{"lowflow": LOW_FLOW_RAW}]
    other = normalize_document({**flow, "id": "/heatSources/hs1/power", "state": []})
    assert other["state"] == []
    assert "state" in flow and flow["state"] == [{"lowflow": 0}]  # copy untouched


def test_allowed_values_come_live_from_each_answer() -> None:
    """OA-U-10: allowedValues keep the case of the plant and follow each
    answer; nothing is rewritten."""
    mode = documents()["/dhwCircuits/dhw1/operationMode"]
    first = to_resource(mode)
    assert first.metadata.allowed_values == ("Off", "low", "high", "ownprogram", "eco")
    changed = to_resource({**mode, "allowedValues": ["Off", "eco"]})
    assert changed.metadata.allowed_values == ("Off", "eco")
    with pytest.raises(InvalidPayload):
        to_resource(mode, path="/dhwCircuits/dhw2/operationMode")
    with pytest.raises(InvalidPayload):
        to_resource(["not", "a", "document"])


def test_no_problem_text_reaches_a_log_line(caplog: pytest.LogCaptureFixture) -> None:
    """OA-U-02: classifying logs nothing of a problem body."""
    caplog.set_level(logging.DEBUG)
    problem = ProblemDetails(403, "https://example.invalid/forbidden", "f" * 32)
    classify(answer(403, problem=problem), now=NOW)
    assert "example.invalid" not in caplog.text
    assert json.dumps(problem_category(403)) == '"forbidden"'
