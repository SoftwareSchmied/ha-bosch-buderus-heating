"""A gateway whose cloud data the cloud refuses with HTTP 428 or 423 (#146).

The cloud answers "precondition required" (428) for every path with content
when a condition on the account or gateway side is not met, for example an
incomplete cloud pairing, and "locked" (423) when the device password was
changed (P01.8). Asking again every minute cannot change that, so the retries
grow: five minutes, then 15, 30 and from the fourth refusal on once an hour.
Any answer with data ends it, and a reload of the integration starts anew.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import timedelta
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .hybrid_gateway_update import ISSUE_KEY as HYBRID_UPDATE_ISSUE_KEY
from .item_errors import ItemErrorLog
from .pointt.redaction import diagnostic_resource_path
from .system_notice import SYSTEM_LOADING, SYSTEM_NOT_DETECTED

if TYPE_CHECKING:
    from .pointt import BatchItemResult, Gateway

_DATA_KEY = "bosch_buderus_heating_gateway_access"
ISSUE_TRANSLATION_KEY = "gateway_precondition"
# P01.8: the repair notice of a changed device password (HTTP 423).
PASSWORD_CHANGED_TRANSLATION_KEY = "gateway_password_changed"
# X111: the notice of an iCom gateway whose pairing in this account, as the
# gateway list reports it, holds no personal password (or does not say).
PERSONAL_PASSWORD_TRANSLATION_KEY = "gateway_precondition_personal_password"
# The notices an unloaded entry ends (P01.9: also the room controller the
# cloud reports as not supported; L-05: the system the gateway loads or has
# not detected; P11.9: the hybrid manager that needs a gateway update). The
# first cycle after a reload shows them again while they still apply.
ISSUE_TRANSLATION_KEYS = frozenset(
    {
        ISSUE_TRANSLATION_KEY,
        PASSWORD_CHANGED_TRANSLATION_KEY,
        PERSONAL_PASSWORD_TRANSLATION_KEY,
        "room_controller_not_supported",
        SYSTEM_LOADING,
        SYSTEM_NOT_DETECTED,
        HYBRID_UPDATE_ISSUE_KEY,
    }
)
PRECONDITION_STATUS = 428
PASSWORD_CHANGED_STATUS = 423
REFUSAL_STATUSES = frozenset({PRECONDITION_STATUS, PASSWORD_CHANGED_STATUS})

PRECONDITION_BACKOFF = (
    timedelta(minutes=5),
    timedelta(minutes=15),
    timedelta(minutes=30),
    timedelta(minutes=60),
)


class AccessPrecondition:
    """The refusals in a row of one coordinator and the pause that follows."""

    __slots__ = ("failures", "status", "until")

    def __init__(self) -> None:
        self.failures = 0
        self.until = 0.0
        # The status of the last refusal: 428 or 423 (P01.8).
        self.status: int | None = None

    @property
    def active(self) -> bool:
        """Whether the last cycle with an answer ended in a refusal."""
        return self.failures > 0

    def refused(self, now: float, status: int = PRECONDITION_STATUS) -> float:
        """Count one more refusal; return the seconds until the next request."""
        self.failures += 1
        self.status = status
        pause = PRECONDITION_BACKOFF[
            min(self.failures, len(PRECONDITION_BACKOFF)) - 1
        ].total_seconds()
        self.until = now + pause
        return pause

    def remaining(self, now: float) -> float:
        """Seconds the pause still holds requests back."""
        return max(0.0, self.until - now) if self.failures else 0.0

    def cleared(self) -> bool:
        """Data arrived: end the state; whether there was one."""
        was_active = self.active
        self.failures = 0
        self.until = 0.0
        self.status = None
        return was_active

    def diagnostics(self, now: float) -> dict[str, object]:
        return {
            "active": self.active,
            # P01.8: 428 (precondition required) or 423 (password changed).
            "status": self.status if self.active else None,
            "refusals_in_a_row": self.failures,
            "next_request_in_seconds": round(self.remaining(now)),
        }


# X111: single readings of an iCom gateway, read once in one bulk request
# when the cloud refuses every root of the discovery with 428. Live values
# an iCom system reports at these paths (outdoor, supply, return, pressure,
# the first heating and hot water circuit); never a write, a password, terms
# of use or a pairing call. One request per refused discovery, and a refused
# discovery runs only after the growing pause (5, 15, 30, then 60 minutes).
# P01-F1: while the gateway runs on these single readings, the main paths
# below are read again once an hour in one bulk request; when one of them
# answers with data, the full discovery runs.
ICOM_LEAF_PROBE_PATHS: tuple[str, ...] = (
    "/system/sensors/temperatures/outdoor_t1",
    "/system/sensors/temperatures/supply_t1",
    "/system/sensors/temperatures/return",
    "/heatSources/actualSupplyTemperature",
    "/heatSources/returnTemperature",
    "/heatSources/systemPressure",
    "/heatSources/actualModulation",
    "/heatSources/flameStatus",
    "/heatingCircuits/hc1/roomtemperature",
    "/heatingCircuits/hc1/actualSupplyTemperature",
    "/heatingCircuits/hc1/currentRoomSetpoint",
    "/heatingCircuits/hc1/operationMode",
    "/dhwCircuits/dhw1/actualTemp",
    "/dhwCircuits/dhw1/currentSetpoint",
    "/dhwCircuits/dhw1/operationMode",
)
ROOT_CHECK_PATHS: tuple[str, ...] = (
    "/gateway",
    "/system",
    "/heatingCircuits",
    "/dhwCircuits",
    "/heatSources",
)
ROOT_CHECK_INTERVAL = timedelta(hours=1)


class LeafProbe:
    """X111: what the single readings answered while the roots were refused.

    Only statuses, counts and path names; never a value of a reading.
    P01-F1: while the single readings are in use, when the main paths are
    checked again and what the last check showed.
    """

    __slots__ = (
        "answered",
        "attempts",
        "failure",
        "root_check_due",
        "root_check_result",
        "root_checks",
        "status_counts",
        "used",
    )

    def __init__(self) -> None:
        self.attempts = 0
        self.status_counts: Counter[str] = Counter()
        self.answered: tuple[str, ...] = ()
        self.failure: str | None = None
        self.used = False
        # P01-F1: the time of the next check of the main paths while the
        # single readings are in use; None otherwise.
        self.root_check_due: float | None = None
        self.root_checks = 0
        self.root_check_result: str | None = None

    @property
    def reading_leaves(self) -> bool:
        """Whether the gateway runs on the single readings of the probe."""
        return self.root_check_due is not None

    def leaves_in_use(self, now: float) -> None:
        """A discovery uses the single readings: check the roots in an hour."""
        self.root_check_due = now + ROOT_CHECK_INTERVAL.total_seconds()

    def roots_answer(self) -> None:
        """A discovery read the main paths: no further check."""
        self.root_check_due = None

    def root_check_wanted(self, now: float) -> bool:
        """Whether the hourly check of the main paths is due."""
        return self.root_check_due is not None and now >= self.root_check_due

    def record_root_check(self, now: float, result: str) -> None:
        """One check of the main paths; the next one follows in an hour."""
        self.root_checks += 1
        self.root_check_result = result
        self.root_check_due = now + ROOT_CHECK_INTERVAL.total_seconds()

    def record(
        self, results: Iterable[BatchItemResult], answered: Iterable[str]
    ) -> None:
        """One answered probe: the status of each reading and those with data."""
        self.attempts += 1
        self.failure = None
        self.status_counts = Counter(
            str(result.server_status or result.status or "none") for result in results
        )
        self.answered = tuple(
            sorted(diagnostic_resource_path(path) for path in answered)
        )
        self.used = bool(self.answered)

    def record_failure(self, category: str) -> None:
        """One probe without an answer (a timeout, a rate limit ...)."""
        self.attempts += 1
        self.failure = category
        self.status_counts = Counter()
        self.answered = ()
        self.used = False

    def diagnostics(self, now: float) -> dict[str, object]:
        return {
            "attempts": self.attempts,
            "failure": self.failure,
            "status_counts": dict(sorted(self.status_counts.items())),
            "answered_paths": list(self.answered),
            "readings_used": self.used,
            # P01-F1: the hourly check of the main paths.
            "reading_single_readings": self.reading_leaves,
            "root_checks": self.root_checks,
            "root_check_result": self.root_check_result,
            "next_root_check_in_seconds": (
                max(0, round(self.root_check_due - now))
                if self.root_check_due is not None
                else None
            ),
        }


class GatewayAccess:
    """What one gateway's cloud access has shown, kept over source restarts.

    A managed source builds a new coordinator with every start attempt; the
    refusals, the failed bulk items and the password flags belong to the
    gateway, so they live here and not in the coordinator.
    """

    __slots__ = (
        "gateway_password_set",
        "item_errors",
        "leaf_probe",
        "precondition",
        "product_type_status",
        "user_password_set",
    )

    def __init__(self) -> None:
        self.precondition = AccessPrecondition()
        self.item_errors = ItemErrorLog()
        # X111: the single readings read while the roots are refused.
        self.leaf_probe = LeafProbe()
        self.user_password_set: bool | None = None
        self.gateway_password_set: bool | None = None
        # P01.9: the last status of a room controller's product type that was
        # no answer with data (400: reported as not supported).
        self.product_type_status: int | None = None

    def note_gateway(self, gateway: Gateway) -> None:
        """Keep what the gateway list says about the passwords (flags only)."""
        if gateway.user_password_set is not None:
            self.user_password_set = gateway.user_password_set
        if gateway.gateway_password_set is not None:
            self.gateway_password_set = gateway.gateway_password_set

    @property
    def has_content(self) -> bool:
        """Whether there is anything to report (views of other kinds have not)."""
        return bool(
            self.precondition.active
            or self.item_errors.counts
            or self.user_password_set is not None
            or self.gateway_password_set is not None
            or self.product_type_status is not None
            or self.leaf_probe.attempts > 0
        )

    def diagnostics(self, now: float) -> dict[str, object]:
        return {
            "precondition": self.precondition.diagnostics(now),
            "bulk_item_errors": self.item_errors.diagnostics(),
            # Only whether the gateway list reports the fields as set.
            "gateway_list": {
                "user_password_set": self.user_password_set,
                "gateway_password_set": self.gateway_password_set,
            },
            **(
                {"product_type_status": self.product_type_status}
                if self.product_type_status is not None
                else {}
            ),
            # X111: added only once a probe ran (no field for other gateways).
            **(
                {"leaf_probe": self.leaf_probe.diagnostics(now)}
                if self.leaf_probe.attempts
                else {}
            ),
        }


def refusal_status(statuses: Iterable[int | None]) -> int | None:
    """The refusal the failed answers of a cycle show, if any (#146, P01.8).

    The statuses of the failed items: 428 and 423 count as a refusal when
    they are more than the other failures that are no routine refusal (403,
    404, 406); the more frequent of the two names it (428 on a tie).
    """
    counts = {PRECONDITION_STATUS: 0, PASSWORD_CHANGED_STATUS: 0}
    other = 0
    for status in statuses:
        if status in counts:
            counts[status] += 1
        elif status not in (403, 404, 406):
            other += 1
    refused = counts[PRECONDITION_STATUS] + counts[PASSWORD_CHANGED_STATUS]
    if refused <= other:
        return None
    if counts[PASSWORD_CHANGED_STATUS] > counts[PRECONDITION_STATUS]:
        return PASSWORD_CHANGED_STATUS
    return PRECONDITION_STATUS


def refusal_translation_key(
    status: int, *, icom: bool, user_password_set: bool | None
) -> str:
    """The repair notice of a refusal (#146, P01.8, X111).

    423: the device password was changed. 428 on an iCom gateway whose
    pairing the gateway list reports without a personal password (empty or
    not reported): the notice names the personal password the pairing of an
    iCom gateway needs. Otherwise the general notice of an incomplete or no
    longer fitting pairing.
    """
    if status == PASSWORD_CHANGED_STATUS:
        return PASSWORD_CHANGED_TRANSLATION_KEY
    if icom and user_password_set is not True:
        return PERSONAL_PASSWORD_TRANSLATION_KEY
    return ISSUE_TRANSLATION_KEY


def app_name(brand: object, room_controller: bool) -> str:
    """The app in which a gateway is paired, by kind and brand (F-19).

    Room controllers are paired in EasyControl (Bosch) or MyMode (Buderus),
    the other gateways in HomeCom Easy (Bosch) or MyBuderus (Buderus).
    Without a known brand both names.
    """
    bosch, buderus = (
        ("EasyControl", "MyMode") if room_controller else ("HomeCom Easy", "MyBuderus")
    )
    if brand == "bosch":
        return bosch
    if brand == "buderus":
        return buderus
    return f"{bosch} / {buderus}"


def gateway_access(
    hass: HomeAssistant, entry_id: str, gateway_id: str
) -> GatewayAccess:
    """The shared access record of one gateway of one entry."""
    records: dict[tuple[str, str], GatewayAccess] = hass.data.setdefault(_DATA_KEY, {})
    return records.setdefault((entry_id, gateway_id), GatewayAccess())


def forget_entry_access(hass: HomeAssistant, entry_id: str) -> None:
    """An unloaded entry starts anew: its pauses, counts and notes end."""
    records: dict[tuple[str, str], GatewayAccess] = hass.data.get(_DATA_KEY, {})
    for key in [key for key in records if key[0] == entry_id]:
        del records[key]
    registry = ir.async_get(hass)
    for domain, issue_id in tuple(registry.issues):
        issue = registry.issues[(domain, issue_id)]
        if (
            domain == DOMAIN
            and issue.translation_key in ISSUE_TRANSLATION_KEYS
            and (issue.data or {}).get("entry_id") == entry_id
        ):
            ir.async_delete_issue(hass, DOMAIN, issue_id)


def access_diagnostics(
    hass: HomeAssistant, entry_id: str, now: float
) -> list[dict[str, object]]:
    """The records of an entry's gateways, numbered by their order here."""
    records: dict[tuple[str, str], GatewayAccess] = hass.data.get(_DATA_KEY, {})
    return [
        {"gateway": number, **record.diagnostics(now)}
        for number, (_, record) in enumerate(
            sorted(
                (
                    (key, value)
                    for key, value in records.items()
                    if key[0] == entry_id and value.has_content
                ),
                key=lambda item: item[0][1],
            ),
            1,
        )
    ]
