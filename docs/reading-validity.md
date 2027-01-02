# Validity of readings

Sensors and binary sensors that show a single reading display it only while it
is valid. The rule is the same for both connections: a reading stays valid for
three polling intervals of its group, counted from the time it was received.
Each cloud interval is extended by the duration of a polling cycle, at most by
one interval, because the next poll starts one interval after the previous
cycle finished. It is the longest cycle since the reading was last received,
including a cycle still in progress, so a slow failed cycle followed by a
quick one does not end a reading a few seconds before the next answer.

| Cloud group | Standard profile | Cloud-friendly profile |
| --- | --- | --- |
| Live values | 3 minutes | 6 minutes |
| Control settings, energy counters, notifications | 15 minutes | 30 minutes (notifications 15) |
| Slow values | 45 minutes | 90 minutes |
| Hourly values | 3 hours | 3 hours |
| Static values such as firmware or brand | no limit | no limit |

Hourly values are the tariff state of an iCom gateway (`/application/tbso/enable`,
`/application/tbso/electricity/tariffID`), lists such as the solar and
ventilation containers without an entity of their own, and readings whose
answer has an unexpected type or unit: they are read once an hour, so a
corrected answer of a later firmware shows without a new discovery.

The group is the one the reading is actually polled in. Local readings follow
their own polling classes in the same way; see [local polling](local-polling.md).
The readings of radio room devices that are read in turn (see
[request behavior](request-behavior.md#radio-devices-read-in-turn)) count the
round of their device as their interval: with 13 devices three minutes, so
their limit is nine minutes plus the cycle extension, with more than 20
devices fifteen minutes. A single missed turn therefore never ends them.

While an entity shows the local value of a paired reading, the cloud reads
that reading only every 15 minutes (see
[source selection](source-selection.md#cloud-reads-while-local-values-are-shown)).
Its cloud value then stays valid for those 15 minutes plus the limit of its
group, for example 18 minutes for a live value, so the slower rate alone
never makes it expire. When the entity shows the cloud value again, the limit
of its group counts from that moment, until the next cloud read, but never
beyond those 15 minutes plus the limit.

## Failed requests

- If there is no answer for the reading itself, the last good value stays
  displayed until its limit: timeouts and connection errors, rate limits (429),
  server errors (5xx), a rejected authorization (401), an unusable or truncated
  response, a reading missing from the response and readings not reached in an
  interrupted cycle. An answer with HTTP 408 or 499 (the cloud got no answer
  in time itself) counts the same: the read is repeated
  once (a single reading of a batch by itself, when other readings of the
  batch answer), and the last good value stays displayed within its limit; the air conditioners and wallboxes hold it as
  well. An HTTP 409 for a value of the variable tariff
  (`/system/variableTariff/...`) also keeps the last value, without a repeat. An HTTP 200 whose text, float or integer value is null
  (also a boolean value, or a value of an answer without a type)
  counts as a reading missing from the response while a good value is stored:
  it does not replace that value, so the hot water entity, for example,
  does not turn unavailable at once. The same holds for an
  answer without any value for a reading that had one (an empty object, or
  one with only references): the reading stays in its polling and shows the
  next normal answer.
- One malformed part of an answer voids only itself. An entry of a batch answer that is no object answers for no
  reading: the readings it would have answered count as missing from the
  response, the others are read as usual. Within a reading, a type that is
  no text, values of another shape than a list or an object, and a
  reference whose path is no valid resource path count as not reported; the
  value and the other references stay.
- A number no reading can have (`NaN`, an infinite
  number, or a whole number beyond the range of a decimal number) voids only
  itself: a value with it counts like a null value (the last good value
  stays), a limit with it counts as not reported.
- An explicit answer for the reading ends it immediately: forbidden (403), not
  found (404), not acceptable (406), other client errors (also 409 outside the
  variable tariff), invalid or unreadable
  data for the reading (also from the follow-up single read) or an unconfirmed
  write. It
  stays ended until the reading is read successfully again; a later failed
  request does not bring the old value back.
- An HTTP 406 is not such an answer when the whole batch is
  refused: at least three readings, none with data, every one answering 406, a
  server error or no answer in time (408, 499). The gateway then refuses briefly as a whole, mostly right
  after a gateway timeout, and the last good values stay displayed within their
  limit like after a server error (see
  [Request behavior](request-behavior.md#a-reading-that-keeps-answering-a-server-error)).
- The same holds for a short wave of HTTP 404: a batch without
  any data in which at least three readings that still show a good value
  answer 404 (the others 404, 406, a server error or no answer in time). The
  gateway had no data for a moment; those readings keep their last good
  values within their limit. Once a value is past its limit, the next 404
  ends it as above.
- A rejected sign-in starts reauthentication. With separately managed
  connections the cloud connection stops and its readings end at once,
  otherwise they end at their limit. A stopped connection is never shown again,
  also not through local values.
- During a long cloud pause, readings therefore expire after three intervals
  at the latest, instead of being shown with an unknown age.
- With an enabled local access, a current local reading of a paired reading
  keeps the sensor available while the whole cloud cycle fails or pauses,
  whether **Use local values for existing entities** is on or off.

A cloud cycle stops starting new requests after 50 seconds. Readings it did
not reach keep their value within its limit and are read first in the next
cycle. After a timeout or a network failure, the bounded follow-up single reads
stop as well instead of waiting for each one. After a firmware update, readings
the gateway does not report right away are kept and still polled; their own
answers decide whether they end.

Expiry becomes visible on time: a timer re-evaluates the affected entities
without any additional request.

A cloud reading whose receive time lies more than one minute in the future no
longer counts, for example after the system clock was set back. A smaller
correction is not detected and extends the reading by at most that amount.

Which clock counts: local readings, request pauses and the silence limit of the
local error list use a clock that never jumps. The validity of cloud readings,
the age of the stored inventory (30 days, also for the dormant view of a
switched-off cloud access) and "last seen" times use the calendar time of Home
Assistant, because they must survive a restart. A clock change therefore shifts
these limits by the size of the change; the case of a clock set back is limited
as described above.

## Display values of several readings

Some entities only show cloud readings, without local values, and are no
control:

- **System pressure status (calculated):** the system pressure and its limits
  each keep their last good value within their validity limit;
- **Holiday mode active**, **Next holiday** and the **Holiday periods** calendar:
  the holiday readings within their validity limit. The calendar offers to
  create, change or delete a holiday only while its readings are current and
  the last cloud cycle succeeded;
- **System fault**, **Active faults** and **Active notifications:** the last
  fault state that a complete read confirmed, while later reads only got no
  answer, for three intervals of the fault list (15 minutes, 3 minutes while
  a fault is active, 6 with the cloud-friendly profile), extended like a reading by the longest cycle
  since. An explicit answer for a fault source (for example 403), invalid
  entries, a rejected sign-in or a stopped cloud connection end it at once.
  Nothing is resolved or announced meanwhile.

The fault sources are read again in the first cycle that answers after such a
failure, after the other readings of that cycle, also when they are not due.
A gateway timeout (504) pauses them for 15 minutes only when other readings of
the same cycle answered: then they are slow themselves. While nothing answers,
nothing is requested for them in addition.

## A short cloud blip

A single failed refresh (a slow or unavailable sign-in service, a gateway
timeout, a server error) does not turn the following entities `unavailable`
for a minute. The same rules hold for every cloud family:

- the generic controls (numbers, selects, switches, program names), the
  hot-water entity, the current COP, the primary-circuit spread and the
  calculated performance factors;
- the room controllers (TC100.2, CT200): the boost switch and its numbers, the
  operating season, the hot-water sensors and the disinfection time, the window
  sensitivity and valve problems of the radio devices, the heating program
  selection and the event calendar. The zone, radio device, system and
  heating circuit entities stay shown by the validity limit above;
- the air conditioners and wallboxes of a PointT gateway: all their sensors,
  controls and the wallbox history;
- the additional cloud devices of the second cloud (air conditioners, water
  heaters, dehumidifiers, air purifiers). The 90-second grace window of a planned
  token renewal is part of this rule (see below).

They keep showing their last values while at most **three refreshes in a row
failed** (about three minutes with the one-minute refresh) and the outage began
less than **five minutes** ago. A fourth failed refresh, or the five minutes, ends
this; the entities are then `unavailable` and return with the first
refresh that answers. The calculated values among them (the
current COP, the primary-circuit and brine spreads, the performance factors and
the boiler efficiency) stay available after that as long as their own inputs
are current, for example read over the local access or still within their
validity limit, like the defrost and activity values. A reading that failed alone while the refresh as a whole
worked is shown with its last good value as long as it failed at most three
times in a row and is within its validity limit above.

For the additional cloud devices the refresh is the connection: a planned token
renewal starts the outage without counting a failure, a lost connection or a
failed reconnect (no connection, server error, request limit, pause) counts one.
The devices keep their availability and their last readings under the same
limits; the first message of the new connection ends the outage. A rejected
sign-in, a changed account, a stopped source, a rejected subscription or an
unexpected error ends it at once.

This only concerns what is shown. A change is never sent from a held value: it
needs a successful current cloud cycle and a current reading, and the setting is
read from the gateway again right before the write. While values are held, a
change is refused with the usual message that the cloud is not reachable, and
nothing is sent. This holds for every family above, including the structured
changes of the room controllers (boost, events, program selection) and the
commands of the wallbox and the air conditioners. Nothing is held after a
rejected sign-in, a sign-in that has to be repeated, a stopped cloud connection or
an unexpected error, and an explicit answer for a reading or for the whole request
(for example 403 or 404) is never held.

Expected, not yet observed on a real installation for the room controllers, air
conditioners, wallboxes and the additional cloud devices; it is covered by tests
that run real cycles with a simulated clock and by tests of each family.

The access token is renewed ten minutes before it ends. A request
that finds the renewal due goes on with the current token, and the renewal runs
in the background; if it fails or is slow, the next attempts follow after 30
seconds, doubling, and at the latest halfway to the end of the current token. The
refresh token is presented only once per attempt, the token request
has at least its 90 seconds (a renewal in the background waits up to five
minutes, see [sign-in renewal](connection-recovery.md#sign-in-renewal)),
and a token the cloud refused is never reused.
Only in the last 30 seconds of the token does a request wait for the renewal.

Diagnostics show `cloud_hold` (limits, whether values are held now, failed
refreshes in a row, holds started and expired) and `last_failed_refresh` (time,
category, and per failed reading the path template, HTTP status, category and
count; at most ten entries, no identifiers) in each gateway `runtime`. The room
controller entities share the `cloud_hold` of the gateway `runtime`; the air
conditioners, the wallboxes and the additional cloud devices each have their own
`cloud_hold` in their report (see [diagnostics](diagnostics.md)).

## What keeps the strict rule

The climate entity of a heating circuit shows its mode, target and room
temperature like the sensors, as long as each reading is within its validity
limit, so a failed or older cloud cycle alone does not make it unavailable.
Changing it still requires current readings of a ready cloud. Every write
requires a successful current cloud cycle; this includes the away mode switch.
Controls and hot-water entities of the generic kind follow the blip rule
above for their display. Other control families (room controller entities,
zone and air-conditioner controls, wallbox controls) are not held and follow
the last cloud cycle. The dew point and the low-salt warning follow the last
cloud cycle and their stored readings, without local values. Nothing is
restored as a current reading after a restart.

Diagnostics show the base limits per group as `validity_limits_seconds` and the
number of readings that are currently past their limit as `resources_expired`
in each gateway `runtime`.

## Reported forms read tolerantly

A reading does not fail on a form that changes nothing about its meaning.
Writing keeps its own strict checks (type, valid limits, step and options).

- A decimal value may also come as a whole number: wherever a reading expects
  `floatValue`, `integerValue` counts as well (catalog paths, temperatures,
  run times, start counters, water softener values, radio signal and the
  firmware repair check). A text never counts as a number.
- Metadata of the wrong type counts as not reported, and the value stays:
  `minValue` or `maxValue` that is not a finite number, a `unitOfMeasure`
  that is not a text, a `writeable` other than a boolean or 0/1, and option
  entries that are not plain values. A `writeable` other than a boolean or
  0/1 makes the resource read-only; a control still needs valid limits, unit
  and options, so a number control without valid limits is not offered. A
  reference entry without a path is skipped. The flags `used` and
  `available` take `true` and `false` in any letter case. Diagnostics name
  the fields read as not reported in `metadata_not_reported`, never their
  content.
- A blank unit of an energy collection is a missing one, as for the start
  counters: the established "no unit means kWh" rule applies.
- The firmware repair compares units in every reviewed spelling (`C`,
  `°C`, `degC`, `ºC`), as the catalog does.
- The high- and low-price deltas of the variable tariff
  (`/system/variableTariff/ch|dhw/highPriceDelta|lowPriceDelta`) are
  temperature differences. Without a unit they are read in kelvin (#81).
- A path whose answer does not fit the expected schema is read once an hour
  instead of only once. A later answer in the expected form is then known
  without a new search; its entity appears with the next search or restart.
- The system pressure (`/heatSources/systemPressure`) treats the state
  `na` (not available) as a marker, on both connections: such a value is
  no pressure and gives no pressure status. So do, as in the apps, the
  primary pump modulation and the flow of a fresh water station
  (`/dhwCircuits/{dhw}/friwaPrimaryPumpModulation`, `volumeFlow`), the pump
  modulation of a solar circuit (`/solarCircuits/{sc}/pumpModulation`) and
  the mean humidity of a zone (`/zones/{zone}/averageActualHumidity`). On
  other readings `na` stays an ordinary named state.
- Unit spellings: `Celsius` is °C and `Fahrenheit` is °F, as are `C`,
  `degC`, `°C`, `ºC` and `F`, `degF`, `°F`, `ºF`, also in another letter case
  (`celsius`, `DEGC`); a lone degree sign (`°` or `º`) is °C, as in the apps;
  kelvin only as `K`. This holds for readings, settings
  and recordings alike. A power in `w` or
  `Watt` is in watts. A sensor with one of these spellings gets its unit,
  device class and state class.
- A temperature without a unit:
  - The measured zone temperatures of a room controller
    (`/zones/znN/temperatureActual`, `temperatureHeatingSetpoint` and
    `nextSetpoint`) are read in °C. An explicit Fahrenheit unit on these
    paths stays refused, as the zone values are shown in °C.
  - On an iCom gateway the following temperatures are read in °C:
    `/system/sensors/temperatures/outdoor_t1`, `supply_t1`,
    `supply_t1_setpoint`, `return` and `chimney`;
    `/heatingCircuits/hcN/roomtemperature`, `actualSupplyTemperature` (also
    under its short name `actualSupplyTemp`) and `currentRoomSetpoint`; `/dhwCircuits/dhwN/actualTemp` and
    `currentSetpoint`; `/heatSources/actualSupplyTemperature`,
    `returnTemperature`, `additionalHeater/flowTemp` and
    `hsN/supplyFlowCondenserTemp`. Settings that are written keep their unit
    check.
  - Every other temperature without a unit stays without one.

Tested with constructed answers; not yet confirmed on a real gateway.

## Placeholders and plausibility windows

Some values stand for "no measurement" rather than a reading. They are shown
as unknown (the entity stays available) and give no value to the long-term
statistics. Entities, names and their default activation do not change. Older
outliers in the statistics stay as they are.

- On every gateway only unambiguous placeholders count, so that no real
  measurement is lost:
  - a temperature (any temperature unit) of -3276.8, -3276.7, 3276.7,
    3276.8, -32768 or 32767, as a whole or a decimal number. -3276.6 or
    -50 °C are readings;
  - the air quality of a ventilation zone
    (`/ventilation/zoneN/maxIndoorAirQuality`) below 0 or 65535;
  - the humidity of a ventilation zone
    (`/ventilation/zoneN/maxRelativeHumidity`) outside 0 to 100 %. 0 and
    100 are readings there.
  A counter or a power of 32767 is no temperature and keeps its value.
- On an iCom gateway (KM200, KM100, KM50, MB LAN 2 and others whose reported
  device type is `icom`) a reading is also unknown outside a plausible
  range:
  - a temperature outside -100 to 200 °C (a Fahrenheit value is converted
    first). Flue gas, chimney and burner temperatures are exempt; they can be
    higher. A solar collector temperature (`collector` in the path) keeps
    only the lower bound, as a collector at standstill can be far above
    200 °C. A temperature whose answer lists its states (`state`, for
    example open and short circuit of its sensor, or an "off" value) has no
    range: only these states are unknown there;
  - a percentage below 0;
  - a pressure outside 0 to 20 bar (mbar, hPa, kPa and Pa are converted).
  Other gateways keep these values.
- A room controller zone that reports a zone or communication error
  (`status` `zone error` or `comm error`) shows its room temperature as
  unknown, in its climate and in its room temperature sensor, instead of a
  possibly outdated value. The lock of its room control stays. Other values of
  the zone (humidity, setpoints) stay shown. Without a status reading, or with
  any other status, the temperature is shown normally.
- A number that no float can hold is no reading on any connection: NaN,
  infinity or a whole number of hundreds of digits. A cloud answer with such
  a value is refused like a malformed one; as a limit, a step or a state it
  counts as not reported and the value stays. A local answer of a K40 with
  such a number is refused as well.

Tested with constructed answers; not yet confirmed on a real gateway.
