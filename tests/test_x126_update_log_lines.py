"""X126: the log lines of the system's software update report in the
diagnostics, strictly reduced.

Only synthetic lines (typical patterns and edge cases); no line of a real
report. A part of a line stays only when it is recognised as harmless; links,
e-mail, IPv4/IPv6 and MAC addresses, UUIDs and the values of identifying
keywords are replaced, anything else is removed. At most the last 50 lines of
200 characters each; never in the log, a state or an attribute.
"""

from __future__ import annotations

import json
import re

import pytest
from homeassistant.core import HomeAssistant
from hypothesis import given
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.diagnostics import (
    _contains_technical_values,
    _gateway_diagnostics,
)
from custom_components.bosch_buderus_heating.discovery_inventory import (
    stored_resource,
)
from custom_components.bosch_buderus_heating.pointt import Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.pointt.redaction import (
    LOG_LINE_LIMIT,
    safe_log_line,
)
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from custom_components.bosch_buderus_heating.system_update import (
    MAX_LOG_LINES,
    REPORT_PATH,
    STATUS_PATH,
    log_diagnostics,
)
from tests.test_p19b_cloud_paths import (
    DISTRIBUTION_SECRET,
    GATEWAY_SECRET,
    RECIPE_SECRET,
    REFUSED,
    Clock,
    PlantCloud,
    _plant,
    _status,
)

ZERO_WIDTH = chr(0x200B)
FULL_WIDTH = "".join(chr(0xFF10 + int(digit)) for digit in "12345678")


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        (
            "Download finished, installing package 4.0.0-charlie (step 3 of 5)",
            "Download finished, installing package 4.0.0-charlie (step 3 of 5)",
        ),
        ("Connecting to 192.0.2.17:8443 failed", "Connecting to [ip] failed"),
        ("full 2001:0db8:85a3:0000:0000:8a2e:0370:7334 ok", "full [ip] ok"),
        (
            "peer 2001:db8::1 and fe80::1%eth0 via [2001:db8::2]:443",
            "peer [ip] and [ip] via [ [ip] ]:443",
        ),
        ("mapped ::ffff:192.0.2.1 ok", "mapped [ip] : [ip] ok"),
        ("MAC 00:1A:2B:3C:4D:5E done", "MAC [mac] done"),
        ("MAC 00-1a-2b-3c-4d-5e done", "MAC [mac] done"),
        ("MAC 001a.2b3c.4d5e done", "MAC [mac] done"),
        ("MAC 001A2B3C4D5E done", "MAC [id] done"),
        ("Serial: 101234567", "Serial: [id]"),
        ("SN 1234-5678-90 ok", "SN [id] ok"),
        ("serial number AB12 CD34 EF56 done", "serial number [id] done"),
        ("S/N: 0012345678", "S/N: [id]"),
        ("gatewayId=123456789 started", "gatewayId= [id] started"),
        ("Gateway 123-456-789 updated", "Gateway [id] updated"),
        ("unit 1234 5678 90 x", "unit [id] x"),
        ("pair a=1234,b=5678 x", "pair [id] x"),
        pytest.param(
            "GET https://update.example.invalid/fw/pkg.bin?token=Zk9xQ2&sig=XY done",
            "GET [url] done",
            id="download_address_with_query",
        ),
        (
            "mirror www.example.invalid/x?y=1 and host.example.invalid/path",
            "mirror [url] and [redacted]",
        ),
        ("mail first.last+tag@example.invalid now", "mail [email] now"),
        ("Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc", "Bearer [id]"),
        ("id 6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b", "id [id]"),
        ("user: Jane Roe, step 2", "user: [redacted] , step 2"),
        pytest.param(
            "password hunter2 token abcdef",
            "password [id] token [id]",
            id="sign_in_words_with_values",
        ),
        ("location: Main Street 12; ok", "location: [redacted] ; ok"),
        (
            "2024-07-24T12:49:14.359Z state=done code=0x1F HTTP_404",
            "2024-07-24T12:49:14.359Z state=done code=0x1F HTTP_404",
        ),
        (
            "Progress 45% of 1024 kB, 3/5 at 12:30:45",
            "Progress 45% of 1024 kB, 3/5 at 12:30:45",
        ),
        ("/var/log/update.log written", "[redacted] written"),
        ("kJhGfDsAqWeRtY random", "[redacted] random"),
        ("version 123.456.789 found", "version [id] found"),
        # Control characters, Unicode: never shown, never splitting an ID.
        ("ok" + chr(0) + "123456" + chr(27) + "[31mERR tail", "[redacted] tail"),
        ("fullwidth " + FULL_WIDTH + " end", "fullwidth [id] end"),
        ("zw AB" + ZERO_WIDTH + "12" + ZERO_WIDTH + "CD34 end", "zw [redacted] end"),
        ("Gr" + chr(0xF6) + chr(0xDF) + "e 12 MB", "[redacted] 12 MB"),
        ("tab\tseparated\nline", "tab separated line"),
        # Nothing harmless left: the line goes.
        ("4711002233", None),
        ("https://update.example.invalid/x", None),
        ("", None),
        ("x" * 5000, None),
    ],
)
def test_a_log_line_keeps_only_what_is_known_to_be_harmless(line, shown) -> None:
    assert safe_log_line(line) == shown


def test_a_long_line_is_cut_to_200_characters() -> None:
    line = "word " * 300
    shown = safe_log_line(line)
    assert shown is not None and len(shown) <= LOG_LINE_LIMIT
    assert shown.startswith("word word")
    # A marker cut at the end goes as a whole.
    marked = "abcd " * 39 + "ab 192.0.2.1 tail"
    shown = safe_log_line(marked)
    assert shown is not None and len(shown) <= LOG_LINE_LIMIT
    assert shown.endswith(" ab")
    # Text beyond the first 2000 characters is never read.
    beyond = "192.0.2.1 " * 200 + "secretword"
    assert "secretword" not in (safe_log_line(beyond) or "")


@pytest.mark.parametrize("value", [None, 5, ["text"], {"msg": "text"}, b"text"])
def test_a_log_line_that_is_no_text_is_not_shown(value) -> None:
    assert safe_log_line(value) is None


WORDS = st.sampled_from(
    ["update", "Download", "step", "of", "ok", "failed", "module", "(", ")", ":", "-"]
)


@given(
    words=st.lists(WORDS, max_size=12),
    serial=st.from_regex(r"[0-9]{8,14}", fullmatch=True),
    split=st.integers(0, 12),
    groups=st.sampled_from([" ", "-", ":", ".", ""]),
)
def test_a_serial_number_never_shows_in_any_form(words, serial, split, groups) -> None:
    grouped = groups.join(serial[n : n + 4] for n in range(0, len(serial), 4))
    parts = list(words)
    parts.insert(min(split, len(parts)), grouped)
    shown = safe_log_line(" ".join(parts)) or ""
    assert serial not in shown.replace(" ", "").replace("-", "").replace(":", "")
    assert not re.search(r"\d{6,}", shown.replace(" ", ""))


@given(st.text(max_size=600))
def test_any_text_gives_a_bounded_plain_line(text) -> None:
    shown = safe_log_line(text)
    if shown is None:
        return
    assert 0 < len(shown) <= LOG_LINE_LIMIT
    assert shown.isascii() and shown.isprintable()
    assert "@" not in shown
    assert not re.search(r"\d{7,}", shown)


def _report(*modules: list[object]) -> Resource:
    return parse_resource(
        {
            "id": REPORT_PATH,
            "type": "updateReport",
            "gatewayId": GATEWAY_SECRET,
            "recipeId": RECIPE_SECRET,
            "values": [
                {
                    "moduleId": GATEWAY_SECRET,
                    "distributionSetId": DISTRIBUTION_SECRET,
                    "status": "SUCCESS",
                    "timeStamp": "1721825354",
                    "logs": logs,
                }
                for logs in modules
            ],
        }
    )


def _lines(module: int, count: int) -> list[object]:
    return [
        {"msg": f"module {module} entry {n}", "timeStampMs": "1721825354359"}
        for n in range(count)
    ]


def test_the_last_50_lines_of_all_modules_are_shown() -> None:
    report = _report(_lines(1, 30), _lines(2, 30), _lines(3, 30))
    found = log_diagnostics(report)
    assert found is not None
    assert found["log_lines_total"] == 90
    assert found["log_lines_considered"] == MAX_LOG_LINES == 50
    assert found["log_lines_removed"] == 0
    lines = found["log_lines"]
    assert isinstance(lines, list) and len(lines) == 50
    assert lines[0] == {
        "module": 2,
        "time": "2024-07-24T12:49:14+00:00",
        "text": "module 2 entry 10",
    }
    assert lines[-1]["text"] == "module 3 entry 29"
    assert {line["module"] for line in lines} == {2, 3}


def test_lines_without_text_or_of_another_shape_count_as_removed() -> None:
    report = _report(
        [
            {"msg": "Install ok", "timeStampMs": "x"},
            {"msg": 5},
            "text",
            {"timeStampMs": "1721825354359"},
            {"msg": "4711002233"},
        ]
    )
    found = log_diagnostics(report)
    assert found == {
        "log_lines_total": 5,
        "log_lines_considered": 5,
        "log_lines_removed": 4,
        "log_lines": [{"module": 1, "time": None, "text": "Install ok"}],
    }
    # The stored inventory keeps no log text: nothing to show from it.
    stored = log_diagnostics(stored_resource(report))
    assert stored is not None
    assert stored["log_lines"] == [] and stored["log_lines_total"] == 5
    assert log_diagnostics(None) is None
    assert log_diagnostics(_status()) is None


# The report of a plant: typical lines with addresses, links and identifiers.
PLANT_LINES = [
    "Download finished, installing package 4.0.0-charlie (step 3 of 5)",
    "Connecting to 192.0.2.17:8443 failed, retry 2",
    "GET https://update.example.invalid/fw/pkg.bin?token=Zk9xQ2Lm7Pq&sig=XYZ done",
    "Gateway 4711-0022-33 serial: 101234567 mac 00:1A:2B:3C:4D:5E",
    "notify installer@example.invalid",
    "4711002233",
]
PLANT_SHOWN = [
    "Download finished, installing package 4.0.0-charlie (step 3 of 5)",
    "Connecting to [ip] failed, retry 2",
    "GET [url] done",
    "Gateway [id] serial: [id] mac [mac]",
    "notify [email]",
]
PLANT_SECRETS = (
    "192.0.2.17",
    "update.example.invalid",
    "Zk9xQ2Lm7Pq",
    "4711-0022-33",
    "101234567",
    "00:1A:2B:3C:4D:5E",
    "installer@example.invalid",
    "4711002233",
    GATEWAY_SECRET,
    DISTRIBUTION_SECRET,
    RECIPE_SECRET,
)


async def test_the_log_lines_of_my_plant_through_real_cycles(
    hass: HomeAssistant, assert_not_logged
) -> None:
    """The report read by the coordinator's own refresh: the diagnostics
    show the reduced lines and mark their technical values; no state, no
    attribute and no log line (debug included) shows a line, reduced or
    not."""
    report = _report(
        [{"msg": line, "timeStampMs": "1721825354359"} for line in PLANT_LINES]
    )
    answers = {STATUS_PATH: _status(), REPORT_PATH: report}

    def factory(clock: Clock) -> PlantCloud:
        return PlantCloud(clock, answers, refused=(*REFUSED, "/system/update"))

    with _plant(hass, factory) as (coordinator, _cloud, _clock):
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        diagnostics = _gateway_diagnostics(1, coordinator)
        logs = diagnostics["system_update_logs"]
        assert isinstance(logs, dict)
        assert [line["text"] for line in logs["log_lines"]] == PLANT_SHOWN
        assert logs["log_lines_total"] == len(PLANT_LINES)
        assert logs["log_lines_removed"] == 1
        assert _contains_technical_values([diagnostics])
        # The reduced lines alone mark the report as one with technical
        # values; without a line they do not.
        assert _contains_technical_values([{"system_update_logs": logs}])
        assert not _contains_technical_values(
            [{"system_update_logs": {**logs, "log_lines": []}}]
        )
        text = json.dumps(diagnostics, default=str)
        for secret in PLANT_SECRETS:
            assert secret not in text, secret
        shown = [
            (sensor.native_value, sensor.extra_state_attributes)
            for item in build_sensor_descriptions(coordinator.resources)
            for sensor in (BoschBuderusSensor(coordinator, item),)
        ]
        for line in (*PLANT_LINES, *PLANT_SHOWN):
            assert line not in repr(shown), line
        assert_not_logged(*PLANT_SECRETS, *PLANT_LINES[:5], *PLANT_SHOWN)
        await coordinator.async_shutdown()


async def test_a_gateway_without_a_report_has_no_log_block(hass: HomeAssistant) -> None:
    def factory(clock: Clock) -> PlantCloud:
        return PlantCloud(clock)

    with _plant(hass, factory) as (coordinator, _cloud, _clock):
        await coordinator.async_refresh()
        assert REPORT_PATH not in coordinator.resources
        diagnostics = _gateway_diagnostics(1, coordinator)
        assert "system_update_logs" not in diagnostics
        await coordinator.async_shutdown()
