"""The access vocabulary and the constellation matrix as data.

Two tables that the dialogs, the documentation and its explainer share:

* ``GLOSSARY``: the words for the user interface in German and English, one
  meaning each, the variants not to use and the patterns that find them. The
  wording test checks every translation and the published documentation with
  these patterns. A word such as "Schnittstelle", "Token" or "Budget" also has
  other, correct meanings (a network interface, the token of the local
  access, the read budget of the local access); it has no pattern of its own,
  only its unambiguous compounds have.
* ``ACCESS_MATRIX``: which of the five operating modes each class of gateway
  supports (L = local only, AL = app account and local, OL = Open Web API and
  local, A = app account only, O = Open Web API only), and why a mode is not
  offered.
* ``recommend()``: the recommendation of the guide "Not sure which access?"
  from three answers, for the dialog and the explainer of the documentation.

``GLOSSARY`` is written as literals, so that a test can read it without
importing the integration. Pure data without Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final


@dataclass(frozen=True, slots=True, kw_only=True)
class Term:
    """One word of the user interface.

    ``avoid`` lists the variants not to use as the vocabulary writes them;
    ``check_de``, ``check_en`` and ``check_all`` are the regular expressions
    that find them in German texts, in English texts and in the texts of
    every language.
    """

    key: str
    de: str
    en: str
    meaning_de: str
    meaning_en: str
    avoid: tuple[str, ...] = ()
    check_de: tuple[str, ...] = ()
    check_en: tuple[str, ...] = ()
    check_all: tuple[str, ...] = ()


GLOSSARY: Final[tuple[Term, ...]] = (
    Term(
        key="access",
        de="Zugang",
        en="access",
        meaning_de=(
            "Eine Anmeldung oder ein Schlüssel, über die Home Assistant eine "
            "Anlage erreicht: App-Konto, Open Web API oder lokaler Zugang."
        ),
        meaning_en=(
            "A sign-in or key through which Home Assistant reaches a system: "
            "the app account, the Open Web API or the local access."
        ),
        avoid=("Schnittstelle", "Eingang"),
    ),
    Term(
        key="app_account",
        de="App-Konto (SingleKey ID)",
        en="app account (SingleKey ID)",
        meaning_de=(
            "Der Cloud-Zugang mit der SingleKey ID, mit der die Anlage in der "
            "Heizungs-App angemeldet ist."
        ),
        meaning_en=(
            "The cloud access with the SingleKey ID that the system is "
            "registered with in the heating app."
        ),
        avoid=("App-Eingang", "Cloud-Schnittstelle"),
        check_de=(r"(?i)\b(?:App|Cloud)-?(?:Eing(?:ang|änge)|Schnittstellen?)\b",),
        check_en=(r"(?i)\b(?:app|cloud) (?:entrances?|interfaces?)\b",),
    ),
    Term(
        key="open_web_api",
        de="Open Web API",
        en="Open Web API",
        meaning_de=(
            "Der Cloud-Zugang für die Gateways K30/K30RF und K40/K40RF mit "
            "einem eigenen Schlüssel aus dem Entwicklerportal des Herstellers; "
            "der Produktname wird nicht übersetzt."
        ),
        meaning_en=(
            "The cloud access for the K30/K30RF and K40/K40RF gateways with a "
            "key of your own from the manufacturer's developer portal; the "
            "product name is not translated."
        ),
        avoid=(
            '"Open API" ohne "Web"',
            '"OpenAPI" in Nutzertexten',
            '"offizielle Schnittstelle" als Gegensatz zum App-Konto',
        ),
        check_de=(r"(?i)\boffiziellen?[rs]? (?:Schnittstellen?|APIs?)\b",),
        check_en=(r"(?i)\bofficial (?:interfaces?|APIs?)\b",),
        check_all=(r"\bOpenAPIs?\b", r"(?i)\bopen[ -]APIs?\b"),
    ),
    Term(
        key="local_access",
        de="lokaler Zugang",
        en="local access",
        meaning_de=(
            "Der Zugang, der die Anlage direkt im Heimnetz liest, ohne die "
            "Hersteller-Cloud."
        ),
        meaning_en=(
            "The access that reads the system directly in the home network, "
            "without the manufacturer's cloud."
        ),
        avoid=("lokale Schnittstelle", '"API" für den lokalen Zugang'),
        check_de=(r"(?i)\blokalen?[rs]? APIs?\b",),
        check_en=(r"(?i)(?<!open )\blocal APIs?\b",),
    ),
    Term(
        key="key",
        de="Schlüssel",
        en="key",
        meaning_de=(
            "Die geheime Zeichenfolge aus dem Entwicklerportal, mit der sich "
            "die Integration an der Open Web API anmeldet; sie hat Rechte und "
            "eine Gültigkeit."
        ),
        meaning_en=(
            "The secret string from the developer portal with which the "
            "integration signs in to the Open Web API; it has rights and a "
            "validity."
        ),
        avoid=("Token (für den Schlüssel)",),
        check_de=(r"(?i)\b(?:API|Schlüssel)-?Tokens?\b",),
        check_en=(r"(?i)\b(?:API|key) tokens?\b",),
    ),
    Term(
        key="change_cloud_access",
        de="Cloud-Zugang einer Anlage ändern",
        en="change the cloud access of a system",
        meaning_de=(
            "Der Schritt, mit dem eine Anlage zwischen App-Konto und Open Web "
            "API wechselt; Entitäten, Verlauf und Automationen bleiben."
        ),
        meaning_en=(
            "The step that moves a system between the app account and the "
            "Open Web API; entities, history and automations stay."
        ),
        avoid=('Paare wie "zur Open API wechseln"',),
        check_de=(
            r"(?i)\b(?:zur|auf die) Open (?:Web )?API "
            r"(?:wechseln|umschalten|umstellen)\b",
        ),
        check_en=(
            r"(?i)\b(?:switch(?:es|ed|ing)?|chang(?:e|es|ed|ing)"
            r"|mov(?:e|es|ed|ing)) to (?:the )?Open (?:Web )?API\b",
        ),
    ),
    Term(
        key="polling",
        de="Abfragetakt",
        en="polling",
        meaning_de="Wie oft die Integration die Werte einer Anlage abfragt.",
        meaning_en="How often the integration reads the values of a system.",
        avoid=("Leseplan (intern)",),
        check_de=(r"(?i)\bLesepl(?:an(?:e?s)?|änen?)\b",),
        check_en=(r"(?i)\bread plans?\b",),
    ),
    Term(
        key="daily_requests",
        de="Anfragen des Tages",
        en="daily requests",
        meaning_de=(
            "Die Zahl der Anfragen, die ein Gateway über die Open Web API in "
            "24 Stunden annimmt; alle Programme mit eigenem Schlüssel am "
            "selben Gateway teilen sie."
        ),
        meaning_en=(
            "The number of requests a gateway accepts through the Open Web API "
            "in 24 hours; all programs with a key of their own on the same "
            "gateway share them."
        ),
        avoid=("Budget (intern)", "Kontingent (intern)"),
        check_de=(
            r"(?i)\b(?:Tages-?|tägliche[ns]? )(?:Budget|Kontingent)\b",
            r"(?i)\b(?:Budget|Kontingent) (?:des|pro|je) Tag(?:es)?\b",
        ),
        check_en=(
            r"(?i)\bdaily (?:request )?(?:budget|quota)s?\b",
            r"(?i)\b(?:budget|quota) (?:per|a) day\b",
        ),
    ),
    Term(
        key="blocked",
        de="gesperrt über diesen Zugang",
        en="not changeable through this access",
        meaning_de=(
            "Ein Wert, der lesbar ist, sich über den aktiven Zugang aber nicht "
            "ändern lässt."
        ),
        meaning_en=(
            "A value that can be read but not changed through the active access."
        ),
        avoid=("nicht verfügbar (für lesbare Werte)",),
        check_de=(
            r"(?i)\bnicht verfügbar über diesen Zugang\b",
            r"(?i)\büber diesen Zugang nicht verfügbar\b",
        ),
        check_en=(
            r"(?i)\b(?:not available|unavailable) (?:through|via|over) "
            r"this access\b",
        ),
    ),
    Term(
        key="cloud_access",
        de="Cloud-Zugang",
        en="cloud access",
        meaning_de=(
            "Der Oberbegriff für den Zugang über die Hersteller-Cloud mit den "
            "Arten App-Konto und Open Web API; eine Anlage nutzt höchstens "
            "einen."
        ),
        meaning_en=(
            "The general term for the access through the manufacturer's cloud, "
            "with the kinds app account and Open Web API; a system uses at most "
            "one."
        ),
    ),
    Term(
        key="open_local_api",
        de="Open Local API",
        en="Open Local API",
        meaning_de=(
            "Die lokale Schnittstelle des Herstellers für das Gateway "
            "K40/K40RF; sie gehört nicht zur Open Web API."
        ),
        meaning_en=(
            "The manufacturer's local interface of the K40/K40RF gateway; it is "
            "not part of the Open Web API."
        ),
    ),
    Term(
        key="specification",
        de="Spezifikation",
        en="specification",
        meaning_de=(
            "Die YAML-Beschreibung der Pfade einer Schnittstelle des "
            "Herstellers; so heißt das Format in der Entwickler-Doku."
        ),
        meaning_en=(
            "The manufacturer's YAML description of the paths of an interface; "
            "the developer documentation calls the format by this name."
        ),
    ),
)


# The five operating modes of a system, in the order the dialogs list them.
MODE_LOCAL: Final = "L"
MODE_APP_LOCAL: Final = "AL"
MODE_OPEN_WEB_API_LOCAL: Final = "OL"
MODE_APP: Final = "A"
MODE_OPEN_WEB_API: Final = "O"
MODES: Final[tuple[str, ...]] = (
    MODE_LOCAL,
    MODE_APP_LOCAL,
    MODE_OPEN_WEB_API_LOCAL,
    MODE_APP,
    MODE_OPEN_WEB_API,
)


@dataclass(frozen=True, slots=True)
class AccessMode:
    """What an operating mode uses: the kind of its cloud access, if any, and
    whether it has the local access."""

    cloud: str | None
    local: bool


ACCESS_MODES: Final[Mapping[str, AccessMode]] = MappingProxyType(
    {
        MODE_LOCAL: AccessMode(None, True),
        MODE_APP_LOCAL: AccessMode("singlekey_cloud", True),
        MODE_OPEN_WEB_API_LOCAL: AccessMode("open_web_api", True),
        MODE_APP: AccessMode("singlekey_cloud", False),
        MODE_OPEN_WEB_API: AccessMode("open_web_api", False),
    }
)

# The classes of gateways and devices with the model names that belong to
# them. "other" covers the air conditioners, wallboxes, room controllers and
# electric water heaters (WDDW2) that only the app account reaches.
GATEWAY_K40: Final = "k40"
GATEWAY_K30: Final = "k30"
GATEWAY_K21: Final = "k21"
GATEWAY_ICOM: Final = "icom"
GATEWAY_OTHER: Final = "other"
GATEWAY_MODELS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        GATEWAY_K40: ("K40", "K40RF", "MX400"),
        GATEWAY_K30: ("K30", "K30RF", "MX300"),
        GATEWAY_K21: ("K21", "K21RF", "MX210", "MX220"),
        GATEWAY_ICOM: ("iCom", "KM200", "IP module"),
        GATEWAY_OTHER: (),
    }
)

# Notes on an offered mode.
NOTE_LOCAL_READ_ONLY: Final = "local_read_only"
NOTE_OPEN_WEB_API_SETTINGS: Final = "open_web_api_settings"
NOTE_DAILY_REQUESTS: Final = "daily_requests"
# Reasons why a mode is not offered.
REASON_NO_LOCAL_ACCESS: Final = "no_local_access"
REASON_NOT_OFFERED: Final = "not_offered"
REASON_REJECTED: Final = "rejected_by_open_web_api"


@dataclass(frozen=True, slots=True)
class Constellation:
    """One cell of the matrix: whether a class of gateway supports a mode,
    with a note on an offered mode (``note``) or the reason why it is not
    offered (``reason``).

    ``local_read_only``: the local access only reads. ``open_web_api_settings``:
    the values are read locally, the settings the Open Web API offers change
    through it. ``daily_requests``: the values are read through the Open Web
    API within the daily requests of the gateway, the settings it offers
    change through it. ``rejected_by_open_web_api``: the Open Web API answers
    422 for this gateway.

    ``hint``: an optional line the guide "Not sure which access?" shows with
    this mode for this gateway (none today), with its text in ``HINT_TEXTS``.
    """

    offered: bool
    note: str | None = None
    reason: str | None = None
    hint: str | None = None


_YES: Final = Constellation(True)
_NO_LOCAL: Final = Constellation(False, reason=REASON_NO_LOCAL_ACCESS)
_NOT_OFFERED: Final = Constellation(False, reason=REASON_NOT_OFFERED)
_REJECTED: Final = Constellation(False, reason=REASON_REJECTED)

ACCESS_MATRIX: Final[Mapping[str, Mapping[str, Constellation]]] = MappingProxyType(
    {
        GATEWAY_K40: MappingProxyType(
            {
                MODE_LOCAL: Constellation(True, NOTE_LOCAL_READ_ONLY),
                MODE_APP_LOCAL: _YES,
                MODE_OPEN_WEB_API_LOCAL: Constellation(
                    True, NOTE_OPEN_WEB_API_SETTINGS
                ),
                MODE_APP: _YES,
                MODE_OPEN_WEB_API: Constellation(True, NOTE_DAILY_REQUESTS),
            }
        ),
        GATEWAY_K30: MappingProxyType(
            {
                MODE_LOCAL: _NO_LOCAL,
                MODE_APP_LOCAL: _NO_LOCAL,
                MODE_OPEN_WEB_API_LOCAL: _NO_LOCAL,
                MODE_APP: _YES,
                MODE_OPEN_WEB_API: Constellation(True, NOTE_DAILY_REQUESTS),
            }
        ),
        GATEWAY_K21: MappingProxyType(
            {
                MODE_LOCAL: _NO_LOCAL,
                MODE_APP_LOCAL: _NO_LOCAL,
                MODE_OPEN_WEB_API_LOCAL: _NO_LOCAL,
                MODE_APP: _YES,
                MODE_OPEN_WEB_API: _NOT_OFFERED,
            }
        ),
        GATEWAY_ICOM: MappingProxyType(
            {
                MODE_LOCAL: _YES,
                MODE_APP_LOCAL: _YES,
                MODE_OPEN_WEB_API_LOCAL: _REJECTED,
                MODE_APP: _YES,
                MODE_OPEN_WEB_API: _REJECTED,
            }
        ),
        GATEWAY_OTHER: MappingProxyType(
            {
                MODE_LOCAL: _NO_LOCAL,
                MODE_APP_LOCAL: _NO_LOCAL,
                MODE_OPEN_WEB_API_LOCAL: _NO_LOCAL,
                MODE_APP: _YES,
                MODE_OPEN_WEB_API: _NOT_OFFERED,
            }
        ),
    }
)


# The mode letter of the cloud of a plant, by kind of access (Plan 4.1).
CLOUD_MODES: Final[Mapping[str, str]] = MappingProxyType(
    {"singlekey_cloud": MODE_APP, "open_web_api": MODE_OPEN_WEB_API}
)


def cloud_mode(kind: str | None, local: bool) -> str | None:
    """The mode of a plant with the cloud of this kind (None: no cloud) and
    with or without its local access; None for a kind without a mode or a
    plant without any access."""
    letter = "" if kind is None else CLOUD_MODES.get(kind)
    if letter is None or not (letter or local):
        return None
    return f"{letter}L" if local else letter


def offered_modes(gateway_class: str) -> tuple[str, ...]:
    """The modes a class of gateway supports, in the order of ``MODES``; none
    for a class the matrix does not know."""
    row = ACCESS_MATRIX.get(gateway_class)
    if row is None:
        return ()
    return tuple(mode for mode in MODES if row[mode].offered)


# The guide "Not sure which access?" (Plan 6.2, N6). The facts its overview
# names: the Open Web API reads about every 15 minutes and changes up to ten
# settings.
OPEN_WEB_API_POLLING_MINUTES: Final = 15
OPEN_WEB_API_SETTINGS: Final = 10

# The answers of its three questions: the gateway (a class of the matrix
# without "other", or "unknown"), whether the system is in the heating app,
# and whether it is in the same home network as Home Assistant.
GUIDE_UNKNOWN: Final = "unknown"
GUIDE_GATEWAYS: Final[tuple[str, ...]] = (
    GATEWAY_K40,
    GATEWAY_K30,
    GATEWAY_K21,
    GATEWAY_ICOM,
    GUIDE_UNKNOWN,
)
ANSWER_YES: Final = "yes"
ANSWER_NO: Final = "no"
HOME_NETWORK_ANSWERS: Final[tuple[str, ...]] = (ANSWER_YES, ANSWER_NO, GUIDE_UNKNOWN)

# Why the guide recommends a mode.
WHY_APP_AND_LOCAL: Final = "app_and_local"
WHY_OTHER_NETWORK: Final = "other_network"
WHY_NO_LOCAL_ACCESS: Final = "no_local_access"
WHY_LOCAL_WITHOUT_APP: Final = "local_without_app"
WHY_REGISTER_FIRST: Final = "register_first"
WHY_UNKNOWN_GATEWAY: Final = "unknown_gateway"
GUIDE_REASONS: Final[tuple[str, ...]] = (
    WHY_APP_AND_LOCAL,
    WHY_OTHER_NETWORK,
    WHY_NO_LOCAL_ACCESS,
    WHY_LOCAL_WITHOUT_APP,
    WHY_REGISTER_FIRST,
    WHY_UNKNOWN_GATEWAY,
)
# The alternatives worth naming below a recommended mode, as far as the
# matrix offers them for the gateway.
_ALTERNATIVES: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        MODE_APP_LOCAL: (MODE_OPEN_WEB_API_LOCAL, MODE_LOCAL),
        MODE_APP: (MODE_OPEN_WEB_API,),
    }
)


@dataclass(frozen=True, slots=True)
class GuideAnswers:
    """The three answers of the guide."""

    gateway: str
    in_app: bool
    home_network: str


@dataclass(frozen=True, slots=True)
class Recommendation:
    """The recommended mode with its reason, the alternatives worth naming
    (best first) and the hint of the matrix cell, if any."""

    mode: str
    reason: str
    alternatives: tuple[str, ...] = ()
    hint: str | None = None


def _offers(gateway: str, mode: str) -> bool:
    row = ACCESS_MATRIX.get(gateway)
    return row is not None and row[mode].offered


def recommend(answers: GuideAnswers) -> Recommendation:
    """The recommendation of the guide (Plan 6.2, rule of recommendation).

    Both cloud accesses need the system in the heating app; the local access
    needs a gateway with a local access in the same home network. An unknown
    gateway (or one the guide does not ask for) gets the app account, which
    every gateway supports; the Open Web API is never the recommendation.
    """
    gateway = answers.gateway
    if gateway not in GUIDE_GATEWAYS or gateway == GUIDE_UNKNOWN:
        return Recommendation(MODE_APP, WHY_UNKNOWN_GATEWAY)
    local = answers.home_network == ANSWER_YES and _offers(gateway, MODE_LOCAL)
    if not answers.in_app:
        if local:
            return _recommendation(gateway, MODE_LOCAL, WHY_LOCAL_WITHOUT_APP, ())
        return _recommendation(gateway, MODE_APP, WHY_REGISTER_FIRST, ())
    if local:
        return _recommendation(gateway, MODE_APP_LOCAL, WHY_APP_AND_LOCAL)
    reason = WHY_OTHER_NETWORK if _offers(gateway, MODE_LOCAL) else WHY_NO_LOCAL_ACCESS
    return _recommendation(gateway, MODE_APP, reason)


def _recommendation(
    gateway: str,
    mode: str,
    reason: str,
    alternatives: tuple[str, ...] | None = None,
) -> Recommendation:
    if alternatives is None:
        alternatives = tuple(
            other for other in _ALTERNATIVES.get(mode, ()) if _offers(gateway, other)
        )
    return Recommendation(mode, reason, alternatives, ACCESS_MATRIX[gateway][mode].hint)


def guide_gateways(mode: str) -> tuple[str, ...]:
    """The classes of gateways among the guide's answers that support a mode,
    in the order of ``GUIDE_GATEWAYS``."""
    return tuple(gateway for gateway in GUIDE_GATEWAYS if _offers(gateway, mode))


# The texts of the hints of the matrix cells (``Constellation.hint``): hint ->
# (German, English), for the guide and the explainer of the documentation;
# none today.
HINT_TEXTS: Final[Mapping[str, tuple[str, str]]] = MappingProxyType({})


def guide_hints(mode: str) -> tuple[str, ...]:
    """The distinct hints of a mode's cells, in the order of ``GUIDE_GATEWAYS``."""
    found: list[str] = []
    for gateway in guide_gateways(mode):
        hint = ACCESS_MATRIX[gateway][mode].hint
        if hint is not None and hint not in found:
            found.append(hint)
    return tuple(found)


def gateway_label(gateway: str) -> str:
    """A class of gateway as the dialogs name it: "K40/K40RF (MX400)", "iCom"."""
    models = GATEWAY_MODELS.get(gateway, ())
    if gateway == GATEWAY_ICOM or len(models) < 3:
        return models[0] if models else gateway
    return f"{'/'.join(models[:2])} ({models[2]})"
