"""The deviation of the gateway's clock from Home Assistant's, as a sensor (0.9.2).

A calculated value (``derived_from``): the time the gateway reports
(``/gateway/DateTime``) minus the time of Home Assistant at the moment that
reading was received. The value is shown in seconds, positive when the
gateway runs ahead. The sensor never sends a request and uses only the
reading of the regular cycle. The action ``set_gateway_clock``
(``gateway_clock_action``, P13.1) sets the clock on request; the rules of
its wire format are here.

A reading without a zone is taken as local time of the installation, the
time zone of Home Assistant; a reading with a zone keeps it. In the hour that
comes twice when the summer time ends, such a reading is taken in the way
closer to the time of Home Assistant. If the gateway
reports another convention, the deviation shows a multiple of whole hours
instead. A reading that is not a time, or a deviation of more than a year,
gives no value. Diagnostic, disabled by default.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .control import track_entity_once
from .coordinator import Freshness
from .device import device_info_for_resource

if TYPE_CHECKING:
    from homeassistant.helpers.device_registry import DeviceInfo
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .platform_scope import DiscoveryLifecycle

CLOCK_PATH: Final = "/gateway/DateTime"
# The spelling older documents give; a gateway reports one of them.
CLOCK_PATHS: Final = (CLOCK_PATH, "/gateway/dateTime")
_MAX_TEXT: Final = 64
MAX_DEVIATION: Final = timedelta(days=366)
# A room controller appends the weekday: "2026-11-10T06:30:00+01:00 Tu".
_DAY_SUFFIX: Final = re.compile(r" (?:Mo|Tu|We|Th|Fr|Sa|Su)\Z")
# P13.1: the only form the clock is set in: local time without a zone, an
# offset or anything else, "2026-11-24T10:00:00".
_PLAIN_CLOCK: Final = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
)
WIRE_FORMAT: Final = "%Y-%m-%dT%H:%M:%S"
# R-17: a room controller's clock, ``/gateway/DateTime`` before
# ``/gateway/time/current``; set in the form it reports: local time, with or
# without its offset (or "Z") and with or without the weekday.
RRC_CLOCK_PATHS: Final = (*CLOCK_PATHS, "/gateway/time/current")
_RRC_CLOCK: Final = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(Z|[+-][0-9]{2}:[0-9]{2})?"
    r"( (?:Mo|Tu|We|Th|Fr|Sa|Su))?"
)
_WEEKDAYS: Final = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
# P13.1: a deviation this close to whole hours suggests another time
# convention of the gateway (a zone or the summer time taken differently).
_HOUR: Final = 3600
_CONVENTION_MIN: Final = 59 * 60
_CONVENTION_REST: Final = 2 * 60


def clock_path(paths: Iterable[str]) -> str | None:
    """The path of the gateway time among ``paths``, if there is one."""
    available = set(paths)
    return next((path for path in CLOCK_PATHS if path in available), None)


def parse_clock(value: object, zone: tzinfo | None) -> datetime | None:
    """The reported time as an aware time, or None for anything else.

    ``zone`` is the time zone a reading without one is taken in.
    """
    if not isinstance(value, str) or not value or len(value) > _MAX_TEXT:
        return None
    try:
        parsed = datetime.fromisoformat(_DAY_SUFFIX.sub("", value.strip()))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        if zone is None:
            return None
        parsed = parsed.replace(tzinfo=zone)
    return parsed


def rrc_clock_path(paths: Iterable[str]) -> str | None:
    """R-17: the clock of a room controller among ``paths``, if any."""
    available = set(paths)
    return next((path for path in RRC_CLOCK_PATHS if path in available), None)


@dataclass(frozen=True, slots=True)
class ClockForm:
    """R-17: the form a room controller reports its clock in."""

    # The offset written after the time ("+01:00", "Z"); None: none.
    offset: str | None
    weekday: bool


def clock_form(value: object) -> ClockForm | None:
    """R-17: the form of a valid reading of a room controller's clock (whose
    weekday, if any, matches its date); None for anything else."""
    if not isinstance(value, str) or (match := _RRC_CLOCK.fullmatch(value)) is None:
        return None
    try:
        local = datetime.fromisoformat(match[1])
    except ValueError:
        return None
    day = match[3]
    if day is not None and day.strip() != _WEEKDAYS[local.weekday()]:
        return None
    return ClockForm(match[2], day is not None)


def _form_moment(value: str, form: ClockForm, zone: tzinfo) -> datetime:
    """The aware time of a reading in a known form."""
    match = _RRC_CLOCK.fullmatch(value)
    assert match is not None  # ``clock_form`` accepted it
    local = datetime.fromisoformat(match[1])
    if form.offset is None:
        return local.replace(tzinfo=zone)
    return datetime.fromisoformat(match[1] + form.offset.replace("Z", "+00:00"))


def form_difference_seconds(value: object, at: datetime, zone: tzinfo) -> int | None:
    """R-17: a reading in a room controller's form minus ``at``, in whole
    seconds; None for any other form. Without an offset the reading is
    local time in ``zone``."""
    form = clock_form(value)
    if form is None:
        return None
    reported = _form_moment(str(value), form, zone)
    return round(_difference(reported, at).total_seconds())


def form_clock_text(moment: datetime, zone: tzinfo, form: ClockForm) -> str:
    """R-17: ``moment`` in the form the controller reports: local time in
    ``zone``, or in the reported offset, with the offset and the weekday
    where the reading has them."""
    if form.offset is None:
        local = moment.astimezone(zone)
        suffix = ""
    else:
        sign = -1 if form.offset.startswith("-") else 1
        hours, minutes = (
            (0, 0) if form.offset == "Z" else map(int, form.offset[1:].split(":"))
        )
        local = moment.astimezone(
            timezone(sign * timedelta(hours=hours, minutes=minutes))
        )
        suffix = form.offset
    text = local.strftime(WIRE_FORMAT) + suffix
    if form.weekday:
        text += f" {_WEEKDAYS[local.weekday()]}"
    return text


def plain_clock(value: object) -> bool:
    """P13.1: whether a reading is a valid time in exactly the set form."""
    if not isinstance(value, str) or _PLAIN_CLOCK.fullmatch(value) is None:
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def clock_text(moment: datetime, zone: tzinfo) -> str:
    """P13.1: ``moment`` as the local time in ``zone``, in the set form."""
    return moment.astimezone(zone).strftime(WIRE_FORMAT)


def _difference(reported: datetime, at: datetime) -> timedelta:
    """``reported`` minus ``at``. A local time without a zone in the hour that
    comes twice when the summer time ends (and in the hour that is skipped
    when it starts) has two readings (``fold`` 0 and 1): the one closer to
    ``at`` counts, so a clock that is right never seems an hour off. A
    reading with its own offset has one reading only."""
    moment = at.astimezone(UTC)
    return min(
        (reported.replace(fold=fold) - moment for fold in (0, 1)),
        key=abs,
    )


def difference_seconds(value: object, at: datetime, zone: tzinfo) -> int | None:
    """P13.1: a reading in the set form minus ``at``, in whole seconds,
    without the one-year limit of the sensor; None for any other form."""
    if not plain_clock(value):
        return None
    reported = datetime.fromisoformat(str(value)).replace(tzinfo=zone)
    return round(_difference(reported, at).total_seconds())


def hour_convention(seconds: int) -> bool:
    """P13.1: whether a deviation is nearly a whole number of hours (at least
    59 minutes, at most 2 minutes from a full hour)."""
    size = abs(seconds)
    rest = size % _HOUR
    return size >= _CONVENTION_MIN and min(rest, _HOUR - rest) <= _CONVENTION_REST


def deviation_seconds(
    value: object, received_at: datetime | None, zone: tzinfo | None
) -> int | None:
    """Gateway time minus Home Assistant time, in whole seconds; None when
    the reading is not a time, was never received, or lies beyond a year."""
    if received_at is None or received_at.tzinfo is None:
        return None
    reported = parse_clock(value, zone)
    if reported is None:
        return None
    difference = _difference(reported, received_at)
    if abs(difference) > MAX_DEVIATION:
        return None
    return round(difference.total_seconds())


class GatewayClockDeviationSensor(
    CoordinatorEntity["BoschBuderusDataUpdateCoordinator"], SensorEntity
):
    """The calculated deviation of the gateway clock, in seconds."""

    _attr_has_entity_name = True
    _attr_translation_key = "gateway_clock_deviation"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:gateway:DateTime:clock_deviation"
        )

    def _path(self) -> str:
        return clock_path(self.coordinator.data or {}) or CLOCK_PATH

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self._path())

    async def async_update(self) -> None:
        """Read with the regular cycle; never a request of its own."""

    def _deviation(self) -> int | None:
        path = self._path()
        snapshot = (self.coordinator.data or {}).get(path)
        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
            or snapshot.resource.path != path
        ):
            return None
        return deviation_seconds(
            snapshot.resource.value,
            snapshot.last_success,
            dt_util.get_default_time_zone(),
        )

    @property
    def available(self) -> bool:
        return super().available and self._deviation() is not None

    @property
    def native_value(self) -> int | None:
        return self._deviation()

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        return {"derived_from": {self._path(): "cloud"}}


def track_clock_deviation_sensor(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensor once the gateway reported its time."""
    registry = er.async_get(coordinator.hass)
    unique_id = f"{coordinator.gateway.gateway_id}:gateway:DateTime:clock_deviation"

    def ready() -> bool:
        return (
            clock_path(coordinator.resources) is not None
            or registry.async_get_entity_id("sensor", DOMAIN, unique_id) is not None
        )

    track_entity_once(
        entry,
        coordinator,
        async_add_entities,
        ready,
        partial(GatewayClockDeviationSensor, coordinator),
    )
