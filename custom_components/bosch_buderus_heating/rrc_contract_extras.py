"""RRC 2.0 contract of the further room controller settings: automatic
absence, notification light, presence sensor, solar yield, hot water
system and hydraulic balancing.

Expected, untested on a real plant beyond the leaf list and the JSON types
of a TC100.2 (issue 122); see ``docs/dev/rrc-packages.md`` for what each
table does.

- Automatic absence and the notification light are string flags
  "true"/"false" without ``allowedValues`` (S2, P38); they become switches
  with exactly these wire values, enabled by default (X67). A plant whose
  flag reads differently gets no switch.
- The list of users of the automatic absence is never requested (it holds
  personal data, see ``resource_catalog``); nothing here reads it, nor a
  user's name, contact, address or location. B-06: only the away status of
  each user (``users/usN/awayStatus``) is read, never written: user 1 is
  probed once per discovery, each further user only after the one before
  answered (at most ``MAX_AUTO_AWAY_USERS``). It is shown as a disabled
  binary sensor named by its number ("User 1 absent"), never by a name.
- The hydraulic balancing (P12.3) is the same kind of string flag: a
  switch with exactly "true"/"false", a configuration entity disabled by
  default, read fresh, written once and read back. It acts on every valve.
  Its binary sensor (``rrc_extras_entities``) stays as it is.
- The coming-home flag and its prediction, the total solar yield and the
  hot water system are read only.
- The presence sensor (R-15): a switch like the app, on writes "high", off
  writes "disable"; a configuration entity disabled by default, only where
  the controller lists both values or, without a list, reads one of them
  (also as "HIGH", "High", "DISABLE" or "Disable"). Another level without a
  list (such as "medium") or a list without one of the two gets no switch: a
  click would replace that level, and a switch that cannot be switched off
  is none. It shows on only
  for "high" (any letter case) and off for every other reading, like the
  app. Its text sensor (the reading) stays.
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Final

from .poll_group import PollGroup
from .rrc_contract_base import RRC_ID, RrcContract
from .write_policies import EnumWritePolicy

AUTO_AWAY: Final = r"^/system/autoAway/enabled$"
NOTIFICATION_LIGHT: Final = r"^/gateway/notificationLight/enabled$"
COMING_HOME: Final = "/system/autoAway/comingHome/active"
COMING_HOME_PREDICTION: Final = "/system/autoAway/comingHome/prediction"
PRESENCE_SENSITIVITY: Final = "/gateway/pirSensitivity"
HYDRAULIC_BALANCING: Final = "/system/hydraulicBalancing/enabled"
HYDRAULIC_BALANCING_PATTERN: Final = rf"^{HYDRAULIC_BALANCING}$"
SOLAR_YIELD: Final = rf"^/solarCircuits/sc{RRC_ID}/totalSolarGain$"
HOT_WATER_SYSTEM: Final = rf"^/dhwCircuits/dhw{RRC_ID}/hotWaterSystem$"
# B-06: the away status of one user of the automatic absence.
AUTO_AWAY_USERS: Final = "/system/autoAway/users"
AWAY_STATUS: Final = r"^/system/autoAway/users/us([1-9][0-9]?)/awayStatus$"
_AWAY_STATUS: Final = re.compile(AWAY_STATUS)
MAX_AUTO_AWAY_USERS: Final = 16
_AWAY: Final = "away"


def away_status_path(number: int) -> str:
    """The away status of user ``number`` (1 based)."""
    return f"{AUTO_AWAY_USERS}/us{number}/awayStatus"


def away_user(path: str) -> int | None:
    """The number of the user whose away status a path is; None otherwise."""
    match = _AWAY_STATUS.fullmatch(path)
    if match is None:
        return None
    number = int(match.group(1))
    return number if number <= MAX_AUTO_AWAY_USERS else None


def next_away_status(path: str) -> str | None:
    """B-06: the next user to probe once a user's away status answered."""
    number = away_user(path)
    if number is None or number >= MAX_AUTO_AWAY_USERS:
        return None
    return away_status_path(number + 1)


def away_status(value: object) -> bool | None:
    """Whether a user is away: ``true``/``false`` (any case, also a JSON
    boolean) or an object whose ``away`` field is one; nothing else of the
    object is looked at. None for any other shape."""
    if isinstance(value, dict):
        value = value.get(_AWAY)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().casefold()
        if text in {"true", "false"}:
            return text == "true"
    return None


def _flag(pattern: str, *, enabled: bool = True) -> EnumWritePolicy:
    """S2/P38: a switch over the strings "true"/"false" and nothing else."""
    return EnumWritePolicy(
        pattern,
        frozenset({"stringValue"}),
        frozenset({"true", "false"}),
        known_only=True,
        enabled_by_default=enabled,
        options_rule="exact",
        fallback_options=("true", "false"),
        on_value="true",
        off_value="false",
    )


# R-15: the values the app writes for the presence sensor.
PRESENCE_ON: Final = "high"
PRESENCE_OFF: Final = "disable"
PRESENCE_PATTERN: Final = rf"^{PRESENCE_SENSITIVITY}$"
PRESENCE_POLICY: Final = EnumWritePolicy(
    PRESENCE_PATTERN,
    frozenset({"stringValue"}),
    frozenset({PRESENCE_ON, PRESENCE_OFF}),
    known_only=True,
    enabled_by_default=False,
    fallback_options=(PRESENCE_ON, PRESENCE_OFF),
    on_value=PRESENCE_ON,
    off_value=PRESENCE_OFF,
    # Without a list only while the reading is one of the two (also as
    # ``equivalent_reads``); with a list only where it has both.
    min_options=2,
    equivalent_reads=MappingProxyType(
        {
            PRESENCE_ON: frozenset({"HIGH", "High"}),
            PRESENCE_OFF: frozenset({"DISABLE", "Disable"}),
        }
    ),
    off_reads_any=True,
)
AUTO_AWAY_POLICY: Final = _flag(AUTO_AWAY)
NOTIFICATION_LIGHT_POLICY: Final = _flag(NOTIFICATION_LIGHT)
# X67: it acts on every valve; it stays disabled.
HYDRAULIC_BALANCING_POLICY: Final = _flag(HYDRAULIC_BALANCING_PATTERN, enabled=False)

CONTRACT = RrcContract(
    name="extras",
    enum_policies=(
        AUTO_AWAY_POLICY,
        NOTIFICATION_LIGHT_POLICY,
        HYDRAULIC_BALANCING_POLICY,
        PRESENCE_POLICY,
    ),
    poll_groups=MappingProxyType(
        {
            AUTO_AWAY: PollGroup.CONTROL,
            NOTIFICATION_LIGHT: PollGroup.CONTROL,
            HYDRAULIC_BALANCING_PATTERN: PollGroup.CONTROL,
            # R-15: the switch with the configuration cadence.
            PRESENCE_PATTERN: PollGroup.CONTROL,
            # B-06: read only, at the pace of the automatic absence.
            AWAY_STATUS: PollGroup.CONTROL,
        }
    ),
    names=MappingProxyType(
        {
            AUTO_AWAY: ("Auto-Abwesenheit", "Automatic absence"),
            NOTIFICATION_LIGHT: ("Benachrichtigungslicht", "Notification light"),
            HYDRAULIC_BALANCING_PATTERN: (
                "Hydraulischer Abgleich",
                "Hydraulic balancing",
            ),
            PRESENCE_PATTERN: ("Präsenzsensor", "Presence sensor"),
        }
    ),
    entity_keys=MappingProxyType(
        {
            AUTO_AWAY: MappingProxyType({"switch": "rrc_auto_away"}),
            NOTIFICATION_LIGHT: MappingProxyType({"switch": "rrc_notification_light"}),
            HYDRAULIC_BALANCING_PATTERN: MappingProxyType(
                {"switch": "rrc_hydraulic_balancing"}
            ),
            PRESENCE_PATTERN: MappingProxyType({"switch": "rrc_presence_sensor"}),
        }
    ),
    read_only_mirrors=(AUTO_AWAY, NOTIFICATION_LIGHT, HYDRAULIC_BALANCING_PATTERN),
    categories=MappingProxyType(
        {
            AUTO_AWAY: "config",
            NOTIFICATION_LIGHT: "config",
            HYDRAULIC_BALANCING_PATTERN: "config",
            PRESENCE_PATTERN: "config",
        }
    ),
    icons=MappingProxyType(
        {
            AUTO_AWAY: "mdi:map-marker-radius-outline",
            NOTIFICATION_LIGHT: "mdi:led-on",
            HYDRAULIC_BALANCING_PATTERN: "mdi:valve",
            PRESENCE_PATTERN: "mdi:motion-sensor",
        }
    ),
    # B-06: a known reading also when it reports an object: never taken for
    # a structure whose former field entities are removed.
    understood=(AWAY_STATUS,),
    # B-06: the first user's away status; the next ones follow in the
    # discovery while each answers (``next_away_status``).
    optional_children=MappingProxyType(
        {r"^/system/autoAway$": ("users/us1/awayStatus",)}
    ),
)
