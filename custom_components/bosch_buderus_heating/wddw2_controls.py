"""P17.3 (L-51): the controls of a WDDW2 electric water heater.

A WDDW2 is recognised by the device type the cloud reports (``wddw2``, P17.0);
these policies apply only to it (``family_controls``). Every control appears
only where the device reports its path as writable with matching values or
limits, is read fresh, sent once and read back. The mode, the manual
setpoint, boost and recirculation are enabled by default; the power of the
device, the safety temperature and the system of units stay disabled (X67).
Without exactly on and off listed, the recirculation is a start button
(S-16, ``WDDW2_RECIRCULATION_START_POLICY``).
Expected, untested on a real device.

Pure data without Home Assistant imports, like ``write_policies``.
"""

from __future__ import annotations

from typing import Final

from .pointt import Resource
from .write_policies import EnumWritePolicy, NumberWritePolicy

# The modes of a WDDW2, as the device names them. P92: a WDDW2 with a Tronic
# control panel (model code ``ewi-dna-mpp``) offers the uses hand wash,
# shower, bath and dish wash instead of eco, smart and scheduling, each with a
# fixed temperature (``temperatureLevels/<use>``, ``wddw2_presets``).
WDDW2_PRESET_MODES: Final = ("handWash", "shower", "bath", "dishWash")
WDDW2_OPERATION_MODES: Final = (
    "eco",
    "manual",
    "smart",
    "scheduling",
    *WDDW2_PRESET_MODES,
)
WDDW2_OPERATION_MODE_POLICY: Final = EnumWritePolicy(
    r"^/dhwCircuits/dhw[0-9]+/operationMode$",
    frozenset({"stringValue"}),
    frozenset(WDDW2_OPERATION_MODES),
    known_only=True,
)
# The temperature of the manual mode (a floating point number in °C, both
# spellings of the path); the device's own limits and step.
WDDW2_MANUAL_SETPOINT_POLICY: Final = NumberWritePolicy(
    r"^/dhwCircuits/dhw[0-9]+/manual[sS]etpoint$",
    "C",
    1.0,
    live_step=True,
)
# Boost: exactly the values the device lists (at least two, the current one
# among them). A device that lists exactly start and stop keeps the extra hot
# water switch of every other gateway (``boost_offered``).
WDDW2_BOOST_POLICY: Final = EnumWritePolicy(
    r"^/dhwCircuits/dhw[0-9]+/charge$",
    frozenset({"stringValue"}),
    frozenset(),
    min_options=2,
    current_required=True,
)
_START_STOP: Final = frozenset({"start", "stop"})


def _on_off(
    pattern: str,
    read_back_delays: tuple[float, ...] | None = None,
    *,
    enabled: bool = False,
) -> EnumWritePolicy:
    return EnumWritePolicy(
        pattern,
        frozenset({"stringValue"}),
        frozenset({"on", "off"}),
        known_only=True,
        enabled_by_default=enabled,
        options_rule="exact",
        on_value="on",
        off_value="off",
        read_back_delays=read_back_delays,
    )


# Power of the whole device (configuration).
WDDW2_APPLIANCE_POWER_POLICY: Final = _on_off(r"^/system/appliance/enabled$")
# Recirculation: the device needs a while to start it (the app speaks of
# five minutes), so the read-back waits longer: after 2, 4 and 8 seconds
# (14 s, as long as the send window allows). A later change shows with the
# next reading.
WDDW2_RECIRCULATION_READ_BACK: Final = (2.0, 4.0, 8.0)
WDDW2_RECIRCULATION_POLICY: Final = _on_off(
    r"^/dhwCircuits/dhw[0-9]+/recirculation/enabled$",
    read_back_delays=WDDW2_RECIRCULATION_READ_BACK,
    enabled=True,
)
# S-16: a device that lists other values than exactly on and off, or none,
# gets a button that only starts the recirculation ("on"), as the vendor's
# app always sends; read back like the switch. Only where "on" is not left
# out of a list the device reports.
WDDW2_RECIRCULATION_START_POLICY: Final = EnumWritePolicy(
    r"^/dhwCircuits/dhw[0-9]+/recirculation/enabled$",
    frozenset({"stringValue"}),
    frozenset({"on"}),
    known_only=True,
    fallback_options=("on",),
    fallback_any_current=True,
    read_back_delays=WDDW2_RECIRCULATION_READ_BACK,
    always_send=True,
    create_entity=False,
)
_ON_OFF: Final = frozenset({"on", "off"})
# The safety temperature (protection against scalding); configuration.
WDDW2_SAFETY_TEMPERATURE_POLICY: Final = _on_off(
    r"^/dhwCircuits/dhw[0-9]+/safetyTemperature$"
)
# U-40: the unit system of the device: only the values it lists (at least
# two, the current one among them); configuration. The integration converts
# the values that go into statistics itself (see docs/wddw2-types.md).
WDDW2_SYSTEM_OF_UNITS_POLICY: Final = EnumWritePolicy(
    r"^/system/systemOfUnits$",
    frozenset({"stringValue"}),
    frozenset(),
    enabled_by_default=False,
    min_options=2,
    current_required=True,
)


def _listed(resource: Resource) -> frozenset[str]:
    return frozenset(
        value for value in resource.metadata.allowed_values if isinstance(value, str)
    )


def recirculation_switch(resource: Resource) -> bool:
    """The switch where the device lists exactly on and off."""
    return _listed(resource) == _ON_OFF


def recirculation_start(resource: Resource) -> bool:
    """The start button otherwise, unless a reported list leaves "on" out."""
    listed = _listed(resource)
    return listed != _ON_OFF and (
        not resource.metadata.allowed_values or "on" in listed
    )


def boost_offered(resource: Resource) -> bool:
    """The boost selection only where the device lists other values than
    exactly start and stop (those keep the switch)."""
    listed = frozenset(
        value for value in resource.metadata.allowed_values if isinstance(value, str)
    )
    return listed != _START_STOP
