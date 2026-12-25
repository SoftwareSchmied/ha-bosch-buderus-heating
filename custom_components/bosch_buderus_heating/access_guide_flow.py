"""The guide "Not sure which access?" of the setup (Plan 6.2, N6).

A menu entry on the first page of the setup opens a short overview of the
accesses (``access_guide``), three optional questions
(``access_guide_questions``) and a recommendation (``access_guide_result``).
One click leads into the step of the chosen way, past the choice on the first
page; the flow keeps the chosen mode and gateway (``access_guide_choice``),
so nothing already answered is asked again. "Back" leads to the first page
from every step. The guide sends no request: its facts and its
recommendation come from ``access_matrix`` (the explainer of the
documentation uses the same ``recommend()``).

Dark until the Open Web API is switched on (Plan 7.1): the menu entry shows
while the registry offers a way that only the guide leads to
(``access_guide_shown``; none today), and the guide names the Open Web API
only while the registry offers it (``mode_offered``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from homeassistant.config_entries import ConfigEntryBaseFlow, ConfigFlowResult
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from . import access_matrix as matrix
from .access_steps import AccessSteps
from .access_types import access_type
from .cloud_auth_flow import DOCS_SITE_URL, DOCS_SITE_URL_DE
from .ha_schema import validation as vol
from .i18n import language_code, localize
from .options_navigation import BACK

STEP_GUIDE: Final = "access_guide"
STEP_QUESTIONS: Final = "access_guide_questions"
STEP_RESULT: Final = "access_guide_result"
# "Back" in a menu of the guide is the first page of the setup itself.
STEP_FIRST_PAGE: Final = "user"
# The step that leads into the setup of each mode.
GO_STEPS: Final[Mapping[str, str]] = MappingProxyType(
    {
        matrix.MODE_APP_LOCAL: "go_app_local",
        matrix.MODE_APP: "go_app",
        matrix.MODE_OPEN_WEB_API_LOCAL: "go_open_web_api_local",
        matrix.MODE_OPEN_WEB_API: "go_open_web_api",
        matrix.MODE_LOCAL: "go_local",
    }
)
# The ways only the guide leads to (the first page names none of them): the
# menu entry of the guide shows while the registry offers one of them, so it
# is switched on with the Open Web API (OA-ON, Plan 7.1), and dark with it.
GUIDE_TARGET_MODES: Final = (matrix.MODE_OPEN_WEB_API_LOCAL, matrix.MODE_OPEN_WEB_API)
# The page of the documentation with the explainer (below the English or
# the German site).
EXPLAINER_PATH: Final = "get-started/choose-access/"

CONF_GATEWAY: Final = "gateway"
CONF_IN_APP: Final = "in_app"
CONF_HOME_NETWORK: Final = "home_network"


def _choice(options: Iterable[str], translation_key: str) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=list(options),
            translation_key=translation_key,
            mode=SelectSelectorMode.LIST,
        )
    )


# Preselected answers lead to the app account, which every gateway supports.
QUESTIONS_SCHEMA: Final = vol.Schema(
    {
        vol.Required(CONF_GATEWAY, default=matrix.GUIDE_UNKNOWN): _choice(
            matrix.GUIDE_GATEWAYS, "access_guide_gateway"
        ),
        vol.Required(CONF_IN_APP, default=matrix.ANSWER_YES): _choice(
            (matrix.ANSWER_YES, matrix.ANSWER_NO), "access_guide_answer"
        ),
        vol.Required(CONF_HOME_NETWORK, default=matrix.GUIDE_UNKNOWN): _choice(
            matrix.HOME_NETWORK_ANSWERS, "access_guide_answer"
        ),
        vol.Optional(BACK, default=False): BooleanSelector(),
    }
)


def access_guide_shown() -> bool:
    """Whether the first page shows the guide: the registry offers a way that
    only the guide leads to."""
    return any(mode_offered(mode) for mode in GUIDE_TARGET_MODES)


def access_guide_entry() -> tuple[str, ...]:
    """The menu entry of the guide on the first page, while it is shown."""
    return (STEP_GUIDE,) if access_guide_shown() else ()


def mode_offered(mode: str) -> bool:
    """Whether the dialogs offer a mode: its cloud access, if any, has a row
    in the registry that is offered."""
    kind = matrix.ACCESS_MODES[mode].cloud
    if kind is None:
        return True
    access = access_type(kind)
    return access is not None and access.offered


@dataclass(frozen=True, slots=True)
class GuideChoice:
    """The way chosen in the guide: the mode and, if answered, the gateway."""

    mode: str
    gateway: str | None


def hint_lines(language: object, hints: Iterable[str]) -> str:
    """The hints with a text (``access_matrix.HINT_TEXTS``), each as a
    paragraph of its own."""
    texts = matrix.HINT_TEXTS
    return "".join(
        f"\n\n{localize(language, *texts[hint])}" for hint in hints if hint in texts
    )


def _gateways(mode: str) -> str:
    return ", ".join(
        matrix.gateway_label(gateway) for gateway in matrix.guide_gateways(mode)
    )


def overview_placeholders(language: object) -> dict[str, str]:
    """The facts of the overview page, from the matrix and its constants."""
    explainer = DOCS_SITE_URL_DE if language_code(language) == "de" else DOCS_SITE_URL
    open_web_api = ""
    if mode_offered(matrix.MODE_OPEN_WEB_API):
        open_web_api = localize(
            language,
            "**Open Web API**: meldet sich über die Hersteller-Cloud mit einem "
            "eigenen Schlüssel aus dem Entwicklerportal des Herstellers an.\n"
            "- Vorteil: Unabhängig von der App-Anmeldung.\n"
            "- Vorteil: Ändert bis zu {settings} Haupteinstellungen.\n"
            "- Nachteil: Nur {gateways}; die Anlage muss auch in der "
            "Heizungs-App sein.\n"
            "- Nachteil: Werte etwa alle {minutes} Minuten, keine Zeitprogramme "
            "und keine Urlaube; alle Programme mit eigenem Schlüssel am selben "
            "Gateway teilen sich seine Anfragen des Tages.",
            "**Open Web API**: signs in through the manufacturer's cloud with a key "
            "of your own from the manufacturer's developer portal.\n"
            "- Pro: Independent of the app sign-in.\n"
            "- Pro: Changes up to {settings} main settings.\n"
            "- Con: Only {gateways}; the system must be in the heating app as "
            "well.\n"
            "- Con: Values about every {minutes} minutes, no time programs and no "
            "holidays; all programs with a key of their own on the same gateway "
            "share its daily requests.",
        ).format(
            settings=matrix.OPEN_WEB_API_SETTINGS,
            gateways=_gateways(matrix.MODE_OPEN_WEB_API),
            minutes=matrix.OPEN_WEB_API_POLLING_MINUTES,
        )
        open_web_api += (
            hint_lines(language, matrix.guide_hints(matrix.MODE_OPEN_WEB_API)) + "\n\n"
        )
    return {
        "app_account_hints": hint_lines(language, matrix.guide_hints(matrix.MODE_APP)),
        "open_web_api": open_web_api,
        "local_gateways": _gateways(matrix.MODE_LOCAL),
        "local_hints": hint_lines(language, matrix.guide_hints(matrix.MODE_LOCAL)),
        "explainer_url": explainer + EXPLAINER_PATH,
    }


def recommendation_text(language: object, mode: str) -> str:
    """The recommended mode as one sentence."""
    match mode:
        case matrix.MODE_APP_LOCAL:
            return localize(
                language,
                "Empfohlen: Cloud und lokaler Zugang mit dem App-Konto",
                "Recommended: cloud and local access with the app account",
            )
        case matrix.MODE_OPEN_WEB_API_LOCAL:
            return localize(
                language,
                "Empfohlen: Cloud und lokaler Zugang mit der Open Web API",
                "Recommended: cloud and local access with the Open Web API",
            )
        case matrix.MODE_OPEN_WEB_API:
            return localize(
                language, "Empfohlen: die Open Web API", "Recommended: the Open Web API"
            )
        case matrix.MODE_LOCAL:
            return localize(
                language,
                "Empfohlen: nur lokaler Zugang",
                "Recommended: local access only",
            )
    return localize(
        language, "Empfohlen: das App-Konto", "Recommended: the app account"
    )


def reason_text(language: object, reason: str) -> str:
    """Why the guide recommends a mode."""
    match reason:
        case matrix.WHY_APP_AND_LOCAL:
            return localize(
                language,
                "Dein Gateway kann beides: das App-Konto für alle Funktionen, den "
                "lokalen Zugang für häufigere und zusätzliche Werte.",
                "Your gateway can use both: the app account for all functions, "
                "the local access for more frequent and additional values.",
            )
        case matrix.WHY_OTHER_NETWORK:
            return localize(
                language,
                "Der lokale Zugang braucht das Gateway im selben Heimnetz wie Home "
                "Assistant; das App-Konto arbeitet über das Internet.",
                "The local access needs the gateway in the same home network as "
                "Home Assistant; the app account works through the internet.",
            )
        case matrix.WHY_NO_LOCAL_ACCESS:
            return localize(
                language,
                "Dieses Gateway hat keinen lokalen Zugang; das App-Konto bietet die "
                "meisten Funktionen.",
                "This gateway has no local access; the app account offers the most "
                "functions.",
            )
        case matrix.WHY_LOCAL_WITHOUT_APP:
            return localize(
                language,
                "Ohne die Anlage in der Heizungs-App geht nur der lokale Zugang. "
                "Für die Bedienung über die Cloud zuerst die Anlage in der "
                "Heizungs-App registrieren.",
                "Without the system in the heating app only the local access "
                "works. To control the system through the cloud, register it in "
                "the heating app first.",
            )
        case matrix.WHY_REGISTER_FIRST:
            return localize(
                language,
                "Beide Cloud-Zugänge brauchen die Anlage in der Heizungs-App: zuerst "
                "dort registrieren, dann das App-Konto einrichten.",
                "Both cloud accesses need the system in the heating app: register "
                "it there first, then set up the app account.",
            )
    return localize(
        language,
        "Das App-Konto funktioniert mit jedem Gateway und passt deshalb auch ohne "
        "bekanntes Gerät. Der Modellname steht auf dem Gerät selbst.",
        "The app account works with every gateway, so it fits without knowing "
        "the device. The model name is printed on the device itself.",
    )


class AccessGuideSteps(AccessSteps[ConfigFlowResult], ConfigEntryBaseFlow):
    """The steps of the guide; the setup flow supplies its first page and the
    steps the guide leads into."""

    # The gateway answered in the questions (None from the overview).
    _access_guide_gateway: str | None = None
    _access_guide_recommendation: matrix.Recommendation | None = None
    # The way chosen in the guide, for the steps after the jump.
    access_guide_choice: GuideChoice | None = None

    if TYPE_CHECKING:
        _then_local: bool

        async def async_step_user(
            self, user_input: dict[str, Any] | None = None
        ) -> ConfigFlowResult: ...

        async def async_step_local_only(
            self, user_input: dict[str, Any] | None = None
        ) -> ConfigFlowResult: ...

        async def async_step_local_only_k40(
            self, user_input: dict[str, Any] | None = None
        ) -> ConfigFlowResult: ...

        async def async_step_p16_icom_local(
            self, user_input: dict[str, Any] | None = None
        ) -> ConfigFlowResult: ...

    async def async_step_access_guide(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The overview of the accesses with their pros and cons."""
        self._access_guide_gateway = None
        options = [STEP_QUESTIONS]
        options += [
            GO_STEPS[mode]
            for mode in (matrix.MODE_APP, matrix.MODE_OPEN_WEB_API, matrix.MODE_LOCAL)
            if mode_offered(mode)
        ]
        return self.async_show_menu(
            step_id=STEP_GUIDE,
            menu_options=[*options, STEP_FIRST_PAGE],
            description_placeholders=overview_placeholders(self.hass.config.language),
        )

    async def async_step_access_guide_questions(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Three questions: gateway, heating app, home network."""
        if user_input is not None:
            if user_input.get(BACK):
                return await self.async_step_user()
            answers = matrix.GuideAnswers(
                gateway=user_input[CONF_GATEWAY],
                in_app=user_input[CONF_IN_APP] == matrix.ANSWER_YES,
                home_network=user_input[CONF_HOME_NETWORK],
            )
            self._access_guide_gateway = answers.gateway
            self._access_guide_recommendation = matrix.recommend(answers)
            return await self.async_step_access_guide_result()
        return self.async_show_form(
            step_id=STEP_QUESTIONS, data_schema=QUESTIONS_SCHEMA, last_step=False
        )

    async def async_step_access_guide_result(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The recommendation first, the alternatives offered below it."""
        recommendation = self._access_guide_recommendation
        if recommendation is None:
            return await self.async_step_access_guide()
        language = self.hass.config.language
        modes = (recommendation.mode, *recommendation.alternatives)
        hints = () if recommendation.hint is None else (recommendation.hint,)
        return self.async_show_menu(
            step_id=STEP_RESULT,
            menu_options=[
                *(GO_STEPS[mode] for mode in modes if mode_offered(mode)),
                STEP_FIRST_PAGE,
            ],
            description_placeholders={
                "recommendation": recommendation_text(language, recommendation.mode),
                "reason": reason_text(language, recommendation.reason),
                "hints": hint_lines(language, hints),
            },
        )

    async def async_step_go_app_local(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Cloud and local access with the app account."""
        return await self._access_guide_go(matrix.MODE_APP_LOCAL)

    async def async_step_go_app(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The app account alone."""
        return await self._access_guide_go(matrix.MODE_APP)

    async def async_step_go_open_web_api_local(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Cloud and local access with the Open Web API."""
        return await self._access_guide_go(matrix.MODE_OPEN_WEB_API_LOCAL)

    async def async_step_go_open_web_api(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The Open Web API alone."""
        return await self._access_guide_go(matrix.MODE_OPEN_WEB_API)

    async def async_step_go_local(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The local access alone."""
        return await self._access_guide_go(matrix.MODE_LOCAL)

    async def _access_guide_go(self, mode: str) -> ConfigFlowResult:
        """One click into the setup of a mode: the sign-in of its cloud access
        (registry step), or the local setup of the gateway answered."""
        gateway = self._access_guide_gateway
        access = matrix.ACCESS_MODES[mode]
        if access.cloud is None:
            self.access_guide_choice = GuideChoice(mode, gateway)
            if gateway == matrix.GATEWAY_K40:
                return await self.async_step_local_only_k40()
            if gateway == matrix.GATEWAY_ICOM:
                return await self.async_step_p16_icom_local()
            return await self.async_step_local_only()
        step = (
            self.access_step(access.cloud, "credential") if mode_offered(mode) else None
        )
        if step is None:
            # Not offered (any more): back to the overview, which leaves it out.
            return await self.async_step_access_guide()
        self.access_guide_choice = GuideChoice(mode, gateway)
        self._then_local = access.local
        return await step()
