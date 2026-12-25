"""Path templates and identifier hashing for diagnostics and logs.

Diagnostics export only allowlisted fields. There is deliberately no generic
helper that tries to remove secrets from arbitrary data or free text: such a
denylist can never be complete. The few free texts a diagnostics report
carries (error texts, the log lines of a software update) keep only what an
allowlist recognises as harmless.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import string
import unicodedata
from collections.abc import Mapping


def resource_path_template(path: str) -> str:
    """Remove installation-specific logical IDs from a PointT path.

    Logs use this template. It first hides every identifier the diagnostics
    hide (D31): before, a zone, heat source, solar circuit or ventilation
    child outside the canonical names stayed visible in the log only. Unlike
    the diagnostics (X146), it hides every unknown child of those roots, also
    one that does not look like an identifier.
    """
    return _logical_template(_masked_children(path, names_shown=False))


# X146: a part of a path that looks like an identifier: a run of five or more
# digits (a serial number, a gateway ID), a hexadecimal run of eight or more
# characters (a MAC address without separators, a UUID part, a token piece)
# or an IPv4 address. A part with any character other than letters, digits,
# "_" and "." (a UUID or MAC address with separators, a text with spaces) or
# longer than 40 characters counts as well. Circuit names and names with a
# few digits (hc1, hs1, dhw1, TB0, tl1, input2) do not.
_PART_SAFE = re.compile(r"[A-Za-z0-9_.]{1,40}")
_PART_IDENTIFIER = re.compile(r"\d{5,}|[0-9A-Fa-f]{8,}|\d{1,3}(?:\.\d{1,3}){3}")
MASKED_PART = "{id}"


def identifier_like(part: str) -> bool:
    """Whether a part of a path could identify an installation (X146)."""
    return _PART_SAFE.fullmatch(part) is None or bool(_PART_IDENTIFIER.search(part))


def masked_path(path: str) -> str:
    """A path with every part that looks like an identifier as ``{id}``."""
    return "/".join(
        MASKED_PART if part and identifier_like(part) else part
        for part in path.split("/")
    )


def _logical_template(path: str) -> str:
    """Replace the canonical logical IDs by their placeholders."""
    path = re.sub(r"^/zones/zn[0-9]+(?=/|$)", "/zones/{zn}", path)
    path = re.sub(r"^/programs/(?!list(?:/|$))[^/]+", "/programs/{pg}", path)
    path = re.sub(r"^/system/holidayModes/[^/]+", "/system/holidayModes/{hm}", path)
    for root, placeholder in (
        ("heatingCircuits", "{hc}"),
        ("dhwCircuits", "{dhw}"),
        ("swCircuits", "{sw}"),
    ):
        path = re.sub(rf"^/{root}/[^/]+", f"/{root}/{placeholder}", path)
    path = re.sub(
        r"^/heatSources/hs\d+(?=/|$)",
        "/heatSources/{hs}",
        path,
        flags=re.IGNORECASE,
    )
    return re.sub(
        r"^/devices/[^/]+(?=/|$)",
        "/devices/{device}",
        path,
        flags=re.IGNORECASE,
    )


# These roots mix logical circuits with static resources. Unknown children must
# not become trusted static names merely because they lack a circuit prefix:
# the logs hide them; the diagnostics show them unless they look like an
# identifier (X146).
_DIAGNOSTIC_STATIC_CHILDREN: dict[str, frozenset[str]] = {
    "heatingCircuits": frozenset({"list"}),
    "dhwCircuits": frozenset({"list", "watertotalconsumption"}),
    "heatSources": frozenset(
        {
            "actualchpower",
            "actualdhwpower",
            "actualheatdemand",
            "actualmodulation",
            "actualpower",
            "actualsupplytemperature",
            "additionalheater",
            # P98 (#166): readings of an iCom gateway directly below the
            # heat sources; before, the diagnostics' templates and the logs
            # showed them as "/heatSources/{hs}".
            "appliancesupplytemperature",
            "burnermodulationsetpoint",
            "burnerpowersetpoint",
            "chimneysweeper",
            "chimneytemperature",
            "chpumpmodulation",
            "chstatus",
            "compressor",
            "currentemergencymode",
            # X130: the auxiliary heater and the fallback operation, read
            # also when the cloud does not list them (P19).
            "eheater",
            "electricitytotalconsumption",
            "emon",
            "emstatus",
            "energymonitoring",
            "fallbackoperation",
            "fanspeed_setpoint",
            "flamestatus",
            "gasairpressure",
            "gastotalconsumption",
            "hybrid",
            "info",
            "list",
            "nominalchpower",
            "nominaldhwpower",
            "numberofrefrigerantcircuitsinstalled",
            "numberofstarts",
            "overallstatus",
            "passivecooling",
            "poolsetpointtemperature",
            "poolstatus",
            "pooltemperature",
            "powersetpoint",
            "pvcontactstate",
            "returntemperature",
            "smartfunction",
            "source",
            "standbymode",
            "supplytemperaturesetpoint",
            "systempressure",
            "systempressurerange",
            "type",
            "workingtime",
        }
    ),
    "solarCircuits": frozenset({"list"}),
    "ventilation": frozenset({"operationmodes"}),
    "zones": frozenset({"configuration", "list"}),
    "programs": frozenset({"list"}),
    "swCircuits": frozenset({"list"}),
}


def diagnostic_resource_path(path: str) -> str:
    """Keep useful logical paths while hiding unrecognized dynamic identifiers.

    X146: an unknown child of a root that mixes circuits with static
    resources stays visible unless it looks like an identifier
    (``identifier_like``); the logs still hide it (resource_path_template).
    """
    return _masked_children(path, names_shown=True)


def _masked_children(path: str, *, names_shown: bool) -> str:
    if match := re.match(r"^/system/holidayModes/([^/]+)(?=/|$)", path):
        if re.fullmatch(r"hm[1-9][0-9]{0,2}", match.group(1)) is None:
            return re.sub(
                r"^/system/holidayModes/[^/]+", "/system/holidayModes/{hm}", path
            )
        return path
    for root, canonical, placeholder in (
        ("heatingCircuits", r"hc\d+", "{hc}"),
        ("dhwCircuits", r"dhw\d+", "{dhw}"),
        ("heatSources", r"hs\d+", "{hs}"),
        ("solarCircuits", r"sc\d+", "{solar}"),
        ("ventilation", r"zone\d+", "{zone}"),
        ("zones", r"(?:zone\d+|zn(?:0|[1-9][0-9]{0,3}))", "{zone}"),
        ("programs", r"pg(?:0|[1-9][0-9]{0,3})", "{pg}"),
        ("swCircuits", r"sw\d+", "{sw}"),
    ):
        match = re.match(rf"^/{root}/([^/]+)(?=/|$)", path, re.IGNORECASE)
        if match is None:
            continue
        identifier = match.group(1)
        if identifier.casefold() in _DIAGNOSTIC_STATIC_CHILDREN[root]:
            return path
        if re.fullmatch(canonical, identifier, re.IGNORECASE):
            return path
        if names_shown and not identifier_like(identifier):
            return path
        return re.sub(
            rf"^/{root}/[^/]+",
            f"/{root}/{placeholder}",
            path,
            count=1,
            flags=re.IGNORECASE,
        )
    return re.sub(
        r"^/devices/[^/]+(?=/|$)",
        "/devices/{device}",
        path,
        flags=re.IGNORECASE,
    )


def anonymize_identifier(value: object, *, salt: bytes) -> str:
    """Return an installation-specific, non-reversible short identifier."""
    digest = hmac.new(salt, str(value).encode("utf-8"), hashlib.sha256).hexdigest()
    return f"id:{digest[:12]}"


# The text fields a failed bulk item may carry. Only these are read, and only
# in the reduced form below; there is no generic clean-up of arbitrary data.
ERROR_DETAIL_FIELDS = ("code", "description", "details", "errorId", "message")
_ERROR_TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_ERROR_NESTED = ("error", "serverResponse", "response", "gatewayResponse")
_TEXT_LIMIT = 120
_TEXT_DISALLOWED = re.compile(r"[^\x00A-Za-z0-9 .,:;()'_-]")
_TEXT_EMAIL = re.compile(r"\S*@\S*")
_TEXT_ADDRESS = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
# A MAC address with colons, hyphens or dots; its parts are too short for the
# identifier rule below.
_TEXT_MAC = re.compile(
    r"(?<![0-9A-Za-z])(?:(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}"
    r"|(?:[0-9A-Fa-f]{4}\.){2}[0-9A-Fa-f]{4})(?![0-9A-Za-z])"
)
# An IPv6 address: eight groups, or fewer around a "::". A clock time such as
# 12:30:45 has neither and stays.
_TEXT_IPV6 = re.compile(
    r"(?<![0-9A-Za-z:])(?=[0-9A-Fa-f:]*[0-9A-Fa-f])"
    r"(?:(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}"
    r"|(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4})*)?::"
    r"(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4})*)?)(?![0-9A-Za-z])"
)
# A word with a digit and six or more characters could be a serial number, a
# gateway ID, a MAC address part or a token; a long run of any kind as well.
_TEXT_IDENTIFIER = re.compile(
    r"(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{6,}|[A-Za-z0-9_\-+/=.]{24,}"
)
# Stands for a removed part until the other characters are reduced; it then
# becomes the visible marker. It never survives from the input.
_REDACTED = "\x00"
_REDACTED_MARK = "[redacted]"
_TEXT_REMOVED = (_TEXT_EMAIL, _TEXT_MAC, _TEXT_ADDRESS, _TEXT_IPV6, _TEXT_IDENTIFIER)
# A marker cut off at the end of the text.
_CUT_MARK = re.compile(r"\[[a-z]*$")
# In a code or error ID: a number of six or more digits (a gateway ID, a
# serial number) or a long hexadecimal run with a digit (a MAC address
# without separators, a UUID part, a token piece).
_CODE_IDENTIFIER = re.compile(r"\d{6,}|(?=[0-9A-Fa-f]*\d)[0-9A-Fa-f]{12,}")
_CODE_OPAQUE = 24


def safe_error_text(value: object) -> str | None:
    """A short plain-words form of a free-text error field, or None.

    Anything that could identify an account, a gateway or a device (e-mail
    addresses, MAC, IPv4 and IPv6 addresses, identifiers with digits, long
    opaque runs) becomes ``[redacted]``, all other characters a space; the
    text is cut at 120 characters. The sign-in service's error description
    uses the same rule.
    """
    if not isinstance(value, str):
        return None
    text = value[:400].replace(_REDACTED, " ")
    for pattern in _TEXT_REMOVED:
        text = pattern.sub(f" {_REDACTED} ", text)
    text = _TEXT_DISALLOWED.sub(" ", text)
    text = " ".join(text.split()).replace(_REDACTED, _REDACTED_MARK)
    text = _CUT_MARK.sub("", text[:_TEXT_LIMIT]).strip()
    return text or None


def _safe_code(token: str) -> str:
    """A code or error ID as given when it cannot identify anything.

    Codes such as ``HTTP_404_NOT_FOUND`` or ``gateway.connection.timeout``
    stay. A long number (a gateway ID, say), a long hexadecimal run, a network
    address or a long run without separators becomes ``other``.
    """
    if (
        _ERROR_TOKEN.fullmatch(token) is None
        or any(
            pattern.search(token)
            for pattern in (_CODE_IDENTIFIER, _TEXT_MAC, _TEXT_ADDRESS)
        )
        or (len(token) >= _CODE_OPAQUE and re.search(r"[_.-]", token) is None)
    ):
        return "other"
    return token


def _safe_detail(value: object, depth: int = 0) -> object:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return value if abs(value) < 10**6 else "other"
    if isinstance(value, str):
        return safe_error_text(value)
    if depth >= 2:
        return None
    if isinstance(value, Mapping):
        return {
            key: reduced
            for key, item in list(value.items())[:5]
            if isinstance(key, str)
            and _ERROR_TOKEN.fullmatch(key)
            and (reduced := _safe_detail(item, depth + 1)) is not None
        } or None
    if isinstance(value, list | tuple):
        return [
            reduced
            for item in value[:5]
            if (reduced := _safe_detail(item, depth + 1)) is not None
        ] or None
    return None


def safe_error_details(item: object) -> dict[str, object] | None:
    """The allowlisted error fields of a failed bulk item, reduced and bounded.

    ``code`` and ``errorId`` are kept only as plain tokens that cannot
    identify anything (else ``other``); ``message``, ``description`` and
    ``details`` as redacted text. The fields come from the item itself or
    from one error object in it.
    """
    if not isinstance(item, Mapping):
        return None
    sources = [item]
    sources.extend(
        nested for key in _ERROR_NESTED if isinstance(nested := item.get(key), Mapping)
    )
    details: dict[str, object] = {}
    for source in sources:
        for name in ERROR_DETAIL_FIELDS:
            if name in details or name not in source:
                continue
            raw = source[name]
            if name in ("code", "errorId"):
                if isinstance(raw, bool) or raw is None:
                    continue
                token = str(raw) if isinstance(raw, int | str) else None
                if token is None:
                    continue
                details[name] = _safe_code(token)
            elif (reduced := _safe_detail(raw)) is not None:
                details[name] = reduced
    return details or None


# X126: the log lines of a software update report, for the diagnostics only
# (never a log record, a state or an attribute). Allowlist: a part of a line
# stays only when it is recognised as harmless (a plain word, a short number,
# a version, a time, a date or punctuation). A recognised address, link or
# identifier is replaced by its kind; anything else by "[redacted]".
LOG_LINE_LIMIT = 200
_LOG_INPUT_LIMIT = 2000
_LOG_URL = re.compile(r"(?i)(?:\b[a-z][a-z0-9+.-]{1,15}://|\bwww\.)\S*")
_LOG_EMAIL = re.compile(r"\S*@\S*")
_LOG_UUID = re.compile(r"(?i)(?<![0-9a-z])[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_LOG_IPV4 = re.compile(
    r"(?<![0-9.])(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2}|:\d{1,5})?(?![0-9.])"
)
_LOG_IPV6 = re.compile(_TEXT_IPV6.pattern + r"(?:%[0-9A-Za-z_.-]{1,16})?")
# A keyword that names an identifier: the value after it goes, also when it
# looks harmless, and so do the parts with a digit that follow it (a serial
# number written in groups). These take the value after a space as well.
_LOG_NAMED = re.compile(
    r"(?i)\b(serial(?:[ _-]?(?:number|no|nr))?|s/n|sn|imei|uuid|guid|"
    r"(?:gateway|device|module|recipe|distribution(?:set)?|update|user|account"
    r"|client|session|installation|product|hardware)[ _-]?id|"
    r"token|secret|password|passwd|pwd|bearer|cookie|signature|ssid)"
    r"(\s*[:=#]\s*|\s+)"
    r"(?!\[(?:url|email|ip|mac|id|redacted)\])"
    r"(\S+(?:\s+(?=\S*\d)(?!\[)\S+)*)"
)
# R6 (Plan 3.19): an API key, also written "x-api-key", "api_key" or "apikey",
# and with quotes around the name or the value (a JSON text, a header line).
_LOG_API_KEY = re.compile(
    r"(?i)(\b(?:x-)?api[ _-]?key)"
    r"([\"']?\s*[:=#]\s*[\"']?|[\"']?\s+[\"']?)"
    r"(?!\[(?:url|email|ip|mac|id|redacted)\])"
    r"([^\s\"']+(?:\s+(?=\S*\d)(?!\[)\S+)*)"
)
# Shorter or more general keywords: only with ":", "=" or "#" before the value.
_LOG_NAMED_SET = re.compile(
    r"(?i)\b(id|mac|ip|host(?:name)?|login|e-?mail|key|pin|auth\w*)"
    r"(\s*[:=#]\s*)"
    r"(?!\[(?:url|email|ip|mac|id|redacted)\])"
    r"(\S+(?:\s+(?=\S*\d)(?!\[)\S+)*)"
)
# A keyword whose value is a text of several words (a name, a place): the
# value goes up to the next comma, semicolon or closing bracket.
_LOG_NAMED_TEXT = re.compile(
    r"(?i)\b(user(?:name)?|account|name|owner|location|address|addr|street"
    r"|city|customer|contact|installer)"
    r"(\s*[:=#]\s*)"
    r"(?!\[(?:url|email|ip|mac|id|redacted)\])"
    r"([^,;)\[\]]+)"
)
_LOG_MARKS = frozenset({"[url]", "[email]", "[ip]", "[mac]", "[id]", "[redacted]"})
_LOG_SPACES = re.compile(r"[\t\n\r\v\f]")
_LOG_WORD_PART = r"(?:[A-Z]{1,12}|[A-Za-z][a-z]{0,23}(?:[A-Z][a-z]{1,23})*)"
_LOG_WORD = re.compile(
    rf"{_LOG_WORD_PART}(?:[-_']{_LOG_WORD_PART}){{0,4}}(?:[-_]\d{{1,4}})?"
    r"|[A-Za-z]{1,3}|(?:[A-Za-z]\.){1,3}[A-Za-z]?"
)
_LOG_NUMBER = re.compile(r"\d{1,5}")
# A number with decimals or a unit: a measure, never part of a serial number.
_LOG_MEASURE = re.compile(
    r"(?i)\d{1,5}(?:[.,]\d{1,3})?(?:%|ms|s|sec|min|h|b|kb|mb|gb|kib|mib|bytes|x)"
    r"|\d{1,5}[.,]\d{1,3}"
)
_LOG_CODE = re.compile(
    r"(?=[A-Za-z]*\d)(?=\d*[A-Za-z])[A-Za-z0-9]{2,5}|0x[0-9A-Fa-f]{1,4}"
)
_LOG_FRACTION = re.compile(r"\d{1,3}/\d{1,3}|[A-Za-z]{1,3}/[A-Za-z]{1,3}")
_LOG_JOINED = re.compile(r"([=,;])")
# A version with at most seven digits (a dotted serial number has more).
_LOG_VERSION = re.compile(
    r"[vV]?\d{1,3}(?:\.\d{1,4}){1,3}(?:[-+][A-Za-z]{1,10}\d{0,2})?"
)
_LOG_STRUCTURED = re.compile(
    # A time of day, a date with or without its time.
    r"\d{1,2}:\d{2}(?::\d{2}(?:[.,]\d{1,6})?)?"
    r"|\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d{1,6})?)?"
    r"(?:Z|[+-]\d{2}:?\d{2})?)?"
)
_LOG_PUNCTUATION = string.punctuation


def _log_token(token: str) -> tuple[str, int]:
    """A token as shown and its weight for a run of numbers: the number of
    letters and digits of a short number or code (0 for anything else)."""
    if token in _LOG_MARKS:
        return token, 0
    if not token.isascii() or not token.isprintable():
        return "[redacted]", 0
    measure = token.strip(_LOG_PUNCTUATION.replace("%", ""))
    if _LOG_MEASURE.fullmatch(measure) and sum(char.isdigit() for char in measure) <= 6:
        return token, 0
    core = token.strip(_LOG_PUNCTUATION)
    if not core:
        return (token, 0) if len(token) <= 8 else ("[redacted]", 0)
    if _LOG_JOINED.search(core):
        # key=value, a list with commas: each part on its own; parts with
        # digits that make six or more characters together are one [id].
        pieces: list[str] = []
        sizes: list[int] = []
        for index, piece in enumerate(_LOG_JOINED.split(token)):
            if index % 2 or not piece:
                pieces.append(piece)
                continue
            reduced, size = _log_token(piece)
            pieces.append(reduced)
            if size:
                sizes.append(size)
        if len(sizes) >= 2 and sum(sizes) >= 6:
            return "[id]", 0
        return "".join(pieces), 0
    if _LOG_WORD.fullmatch(core) and len(core) <= 40:
        return token, 0
    if _LOG_STRUCTURED.fullmatch(core) or _LOG_FRACTION.fullmatch(core):
        return token, 0
    if _LOG_VERSION.fullmatch(core) and sum(char.isdigit() for char in core) <= 7:
        return token, 0
    if _LOG_NUMBER.fullmatch(core) or _LOG_CODE.fullmatch(core):
        return token, sum(char.isalnum() for char in core)
    if sum(char.isalnum() for char in core) >= 6 and any(
        char.isdigit() for char in core
    ):
        return "[id]", 0
    return "[redacted]", 0


def safe_log_line(value: object) -> str | None:
    """A log line of a software update reduced to what is known to be
    harmless, at most ``LOG_LINE_LIMIT`` characters; None for no text or a
    line with nothing harmless left.

    Links (whole, with their query and tokens), e-mail addresses, IPv4 and
    IPv6 addresses, MAC addresses and UUIDs become ``[url]``, ``[email]``,
    ``[ip]``, ``[mac]`` and ``[id]``; the value after a keyword that names an
    identifier (serial number, gateway ID, token, password, ...) becomes
    ``[id]``. Of the rest only plain words, short numbers and codes (at most
    five characters), versions, times, dates and punctuation stay; several
    short numbers or codes in a row with six or more characters in all (a
    serial number in groups) become ``[id]``, a longer run with a digit as
    well, anything else (other characters, control characters, paths, opaque
    runs) ``[redacted]``.
    """
    if not isinstance(value, str):
        return None
    text = value
    if len(text) > _LOG_INPUT_LIMIT:
        # The part cut off at the end is dropped whole, never shown in part.
        text = re.sub(r"\S*$", "", text[:_LOG_INPUT_LIMIT])
    text = unicodedata.normalize("NFKC", text)
    text = _LOG_SPACES.sub(" ", text)
    text = "".join(
        " " if unicodedata.category(char) in ("Zs", "Zl", "Zp") else char
        for char in text
    )
    for pattern, mark in (
        (_LOG_URL, "[url]"),
        (_LOG_EMAIL, "[email]"),
        (_LOG_UUID, "[id]"),
        (_TEXT_MAC, "[mac]"),
        (_LOG_IPV4, "[ip]"),
        (_LOG_IPV6, "[ip]"),
    ):
        text = pattern.sub(f" {mark} ", text)
    text = _LOG_NAMED_TEXT.sub(lambda match: f"{match[1]}{match[2]} [redacted] ", text)
    for pattern in (_LOG_API_KEY, _LOG_NAMED, _LOG_NAMED_SET):
        text = pattern.sub(lambda match: f"{match[1]}{match[2]} [id] ", text)
    shown: list[str] = []
    run: list[int] = []  # the positions in ``shown`` of the current run
    weight = 0
    for token in text.split(" "):
        if not token:
            continue
        reduced, size = _log_token(token)
        if size:
            run.append(len(shown))
            weight += size
            shown.append(reduced)
            continue
        if reduced == token and not token.strip(_LOG_PUNCTUATION) and run:
            shown.append(reduced)  # punctuation between the parts of a run
            continue
        _close_run(shown, run, weight)
        run, weight = [], 0
        shown.append(reduced)
    _close_run(shown, run, weight)
    kept = [token for token in shown if token]
    collapsed: list[str] = []
    for token in kept:
        if not (collapsed and token in _LOG_MARKS and collapsed[-1] == token):
            collapsed.append(token)
    if not any(
        token not in _LOG_MARKS and any(char.isalnum() for char in token)
        for token in collapsed
    ):
        return None
    line = " ".join(collapsed)
    if len(line) > LOG_LINE_LIMIT:
        line = _CUT_MARK.sub("", line[:LOG_LINE_LIMIT]).rstrip()
    return line or None


def _close_run(shown: list[str], run: list[int], weight: int) -> None:
    """Several short numbers or codes in a row with six or more characters in
    all become one ``[id]`` (the punctuation between them goes as well)."""
    if len(run) < 2 or weight < 6:
        return
    first, last = run[0], run[-1]
    shown[first] = "[id]"
    for index in range(first + 1, last + 1):
        shown[index] = ""
