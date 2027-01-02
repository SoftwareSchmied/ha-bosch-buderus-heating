"""The rate limit headers of the Open Web API (Plan 3.7, RFC 9651 lists).

Measured (Phase 0), lower case names, one line each, rules in quotes::

    ratelimit: "default";a=999;w=87, "burst";a=9;w=1
    ratelimit-policy: "default";q=1000;w=86400, "burst";q=10;w=1

In ``RateLimit``, ``a`` is the number of requests left and ``w`` the seconds
until the next one; the older name ``r`` counts as ``a``, ``t`` is kept for the
diagnostics only. In ``RateLimit-Policy``, ``q`` is the quota and ``w`` the
window in seconds. Header names, rule names and parameter names are read
without regard to case, entries with or without quotes, in any order, and
several header lines are joined. An entry with a value that is no whole
number, or a negative one, is unusable and left out; unknown rules and
parameters are ignored. The parser never raises: what it cannot read is "no
header" (None).

Imports neither Home Assistant nor aiohttp itself.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final, Protocol, runtime_checkable

from ..pointt.retry_after import parse_retry_after

RATE_LIMIT: Final = "ratelimit"
RATE_LIMIT_POLICY: Final = "ratelimit-policy"
RETRY_AFTER: Final = "retry-after"
# The rules of the specification: the daily rule, the rule per second and
# the write rule of a path.
DEFAULT_RULE: Final = "default"
BURST_RULE: Final = "burst"
WRITE_RULE: Final = "write"
KNOWN_RULES: Final = frozenset({DEFAULT_RULE, BURST_RULE, WRITE_RULE})
# A pause the server asks for is honoured up to one day; longer values are
# nonsense and bounded (OA-U-04).
MAX_PAUSE_SECONDS: Final = 86400.0
MIN_PAUSE_SECONDS: Final = 1.0
# Bounds that keep a hostile header cheap.
_MAX_HEADER_TEXT: Final = 4096
_MAX_MEMBERS: Final = 32
# RFC 9651: an integer has at most 15 digits.
_INTEGER: Final = re.compile(r"-?[0-9]{1,15}")
_TOKEN: Final = re.compile(r"[A-Za-z*][A-Za-z0-9!#$%&'*+.^_\x60|~:/-]*")
_KEY: Final = re.compile(r"[A-Za-z*][A-Za-z0-9_.*-]*")


@runtime_checkable
class _MultiHeaders(Protocol):
    def getall(self, key: str, default: list[str]) -> list[str]: ...


@dataclass(frozen=True, slots=True)
class RuleState:
    """One rule of ``RateLimit``: requests left and seconds to the next one."""

    name: str
    available: int
    wait: int | None = None
    # ``t`` of an older form of the header; for the diagnostics only.
    reset: int | None = None


@dataclass(frozen=True, slots=True)
class RulePolicy:
    """One rule of ``RateLimit-Policy``: its quota per window (seconds)."""

    name: str
    quota: int
    window: int


@dataclass(frozen=True, slots=True)
class RateLimits:
    """The usable content of the rate limit headers of one answer."""

    rules: Mapping[str, RuleState]
    policies: Mapping[str, RulePolicy]

    def violated(self) -> frozenset[str]:
        """The rules with nothing left (``a=0``): the ones a 429 broke."""
        return frozenset(
            name for name, rule in self.rules.items() if not rule.available
        )

    def wait_of(self, names: Iterable[str]) -> float | None:
        """The longest ``w`` of these rules, None without one."""
        waits = [
            self.rules[name].wait
            for name in names
            if name in self.rules and self.rules[name].wait is not None
        ]
        return float(max(w for w in waits if w is not None)) if waits else None


def header_lines(headers: Mapping[str, object], name: str) -> list[str]:
    """Every line of a header, whatever the case of its name.

    Takes a multi-value header object (aiohttp's) or a plain mapping whose
    value is a text or a list of texts.
    """
    wanted = name.casefold()
    if isinstance(headers, _MultiHeaders):
        found = [str(line) for line in headers.getall(name, [])]
        if found:
            return found
    lines: list[str] = []
    for key, value in headers.items():
        if not isinstance(key, str) or key.casefold() != wanted:
            continue
        if isinstance(value, str):
            lines.append(value)
        elif isinstance(value, list | tuple):
            lines.extend(item for item in value if isinstance(item, str))
    return lines


def has_rate_headers(headers: Mapping[str, object]) -> bool:
    """Whether the answer names a rate limit at all (usable or not)."""
    return bool(
        header_lines(headers, RATE_LIMIT) or header_lines(headers, RATE_LIMIT_POLICY)
    )


def _joined(headers: Mapping[str, object], name: str) -> str | None:
    lines = header_lines(headers, name)
    if not lines:
        return None
    text = ", ".join(lines)
    return text if len(text) <= _MAX_HEADER_TEXT else None


def _string(text: str, start: int) -> tuple[str, int] | None:
    """An RFC 9651 string from text[start] (the quote) to its closing quote."""
    out: list[str] = []
    index = start + 1
    while index < len(text):
        char = text[index]
        if char == "\\":
            if index + 1 >= len(text) or text[index + 1] not in '"\\':
                return None
            out.append(text[index + 1])
            index += 2
            continue
        if char == '"':
            return "".join(out), index + 1
        if not " " <= char <= "~":
            return None
        out.append(char)
        index += 1
    return None


def _bare(text: str, start: int) -> tuple[object, int] | None:
    """A bare item: a string, a token, a number or a boolean."""
    if start >= len(text):
        return None
    if text[start] == '"':
        return _string(text, start)
    if text[start] == "?" and text[start + 1 : start + 2] in ("0", "1"):
        return text[start + 1] == "1", start + 2
    end = start
    while end < len(text) and text[end] not in ",;":
        end += 1
    word = text[start:end].strip()
    if _INTEGER.fullmatch(word):
        return int(word), end
    if _TOKEN.fullmatch(word):
        return word, end
    # A decimal or anything else: kept as a marker that is no whole number.
    return (_NOT_INTEGER if word else None), end


class _NotInteger:
    """A parameter value that is no whole number (the entry is unusable)."""


_NOT_INTEGER: Final = _NotInteger()


def _members(text: str) -> list[tuple[str, dict[str, object]]]:
    """The members of an RFC 9651 list: name and parameters. A member with a
    syntax error is left out; the others stay."""
    members: list[tuple[str, dict[str, object]]] = []
    index = 0
    while index < len(text) and len(members) < _MAX_MEMBERS:
        while index < len(text) and text[index] in " \t,":
            index += 1
        if index >= len(text):
            break
        item = _bare(text, index)
        valid = item is not None and isinstance(item[0], str)
        index = item[1] if item is not None else index + 1
        name = item[0] if item is not None and isinstance(item[0], str) else ""
        params: dict[str, object] = {}
        while index < len(text) and text[index] != ",":
            if text[index] in " \t":
                index += 1
                continue
            if text[index] != ";":
                valid = False
                index += 1
                continue
            index += 1
            while index < len(text) and text[index] == " ":
                index += 1
            end = index
            while end < len(text) and text[end] not in "=;,":
                end += 1
            key = text[index:end].strip()
            if not _KEY.fullmatch(key):
                valid = False
                index = end
                continue
            if end < len(text) and text[end] == "=":
                value = _bare(text, end + 1)
                if value is None:
                    valid = False
                    index = end + 1
                    continue
                params.setdefault(key.casefold(), value[0])
                index = value[1]
            else:
                params.setdefault(key.casefold(), True)
                index = end
        if valid and name:
            members.append((name.casefold(), params))
    return members


def _whole(value: object) -> int | None:
    """A non-negative whole number, else None (the entry is unusable)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _rules(text: str) -> dict[str, RuleState]:
    rules: dict[str, RuleState] = {}
    for name, params in _members(text):
        if name not in KNOWN_RULES or name in rules:
            continue
        raw_available = params["a"] if "a" in params else params.get("r")
        available = _whole(raw_available)
        wait = _whole(params["w"]) if "w" in params else None
        reset = _whole(params["t"]) if "t" in params else None
        if available is None or ("w" in params and wait is None):
            continue
        rules[name] = RuleState(name, available, wait, reset)
    return rules


def _policies(text: str) -> dict[str, RulePolicy]:
    policies: dict[str, RulePolicy] = {}
    for name, params in _members(text):
        if name not in KNOWN_RULES or name in policies:
            continue
        quota, window = _whole(params.get("q")), _whole(params.get("w"))
        if not quota or not window:
            continue
        policies[name] = RulePolicy(name, quota, window)
    return policies


def parse_rate_limits(headers: Mapping[str, object]) -> RateLimits | None:
    """The usable rate limit headers of an answer; None when there is none
    (missing, broken or only unknown rules). Never raises."""
    try:
        rule_text = _joined(headers, RATE_LIMIT)
        policy_text = _joined(headers, RATE_LIMIT_POLICY)
        rules = _rules(rule_text) if rule_text else {}
        policies = _policies(policy_text) if policy_text else {}
    except Exception:  # pragma: no cover - the parser is total; a last guard
        return None
    if not rules:
        return None
    return RateLimits(rules, policies)


def retry_after(headers: Mapping[str, object], *, now: float) -> float | None:
    """``Retry-After`` in seconds (delta seconds or an HTTP date against the
    wall clock ``now``); None when it is missing or nonsense."""
    lines = header_lines(headers, RETRY_AFTER)
    if len(lines) != 1:
        return None
    try:
        return parse_retry_after(lines[0], now=now)
    except Exception:  # pragma: no cover - parse_retry_after does not raise
        return None


def bounded_pause(seconds: float | None, *, default: float) -> float:
    """A pause the server asked for, bounded to one second up to one day;
    ``default`` when it gave none."""
    if seconds is None or not math.isfinite(seconds):
        seconds = default
    return min(MAX_PAUSE_SECONDS, max(MIN_PAUSE_SECONDS, seconds))
