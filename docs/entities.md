<!-- site:catalog -->

# Entities and polling

<a id="new-pointt-controls-in-the-development-version"></a>

<a id="new-pointt-controls-in-beta7"></a>

## PointT controls

These PointT entities are separate from the additional-cloud device families
described below.

| Entity | Sources in the same discovered circuit | Supported commands |
| --- | --- | --- |
| Heating-circuit climate | `operationMode`, `manualRoomSetpoint`, `currentRoomSetpoint`, `temporaryRoomSetpoint`, valid `roomtemperature` and known heating context; on K30/K40 also `cooling/operationMode` and `cooling/roomTempSetpoint` | Offered Off, Heat/manual and Auto modes; manual target in manual mode; in Auto mode a temporary target where the circuit offers a writable temporary setpoint. On K30/K40 a cooling circuit shows its cooling side (off, cool, auto, as offered); an iCom circuit without an off mode is switched off with the setpoint 0 ([heating controls](heating-controls.md)) |
| Clear temporary setpoint (button) | `temporaryRoomSetpoint`, `operationMode` | Writes -1 to end an active temporary setpoint in Auto mode; also where the reported limits leave -1 out, then created disabled |
| PointT hot water | `actualTemp`, `currentSetpoint`, `operationMode`, the temperature levels | Offered, understood operating modes; a temperature control for the level active now ([hot water](pointt-hot-water.md#temperature-control)) |

The combined entities use existing polling data and remain on the same appliance
device. They can appear during polling when their required capabilities become
usable. Existing number and select entities keep their IDs and user settings;
the heating mode, manual target and hot-water mode controls move to
**Configuration**. Numeric controls use input fields instead of sliders.

Every number entity that holds a temperature (setpoints, levels,
supply limits, outdoor thresholds, the boost temperature) has the device class
*temperature*; the temperature offset of a room controller's radio device is a
*temperature difference*. Home Assistant shows these settings in the
temperature unit of your installation. The integration converts the step with
them (0.5 °C becomes 0.9 °F) and sends a value set in °F as the nearest step
in the gateway's unit, as the thermostats do. On installations with °F,
automations and scripts that set these numbers now use °F values; please
check them after the update. Entity IDs, unique IDs and enablement stay as
they were.

A gateway that reports a temperature in Fahrenheit (`F`, `°F`,
`ºF`) gets the same temperature sensors as one in Celsius; Home Assistant
converts the reading to the unit of your installation, and the firmware
repair does not count Fahrenheit as an incompatible unit. Kelvin is no
temperature unit for these readings. The manual and temporary setpoints of a
zone stay in Celsius only, as the zone controls write them in Celsius.
Tested with simulated readings only;
not yet confirmed on a real gateway with Fahrenheit.

The [controls dialog](heating-controls.md) groups settings and keeps edits as
a draft until Apply. Individual device-page controls write immediately.
The [PointT hot-water guide](pointt-hot-water.md) distinguishes the read-only
active target from the separate Eco, Eco+ and Comfort start temperatures.

On a real installation, a manual target change from 19.0 to
18.5 °C and back through the controls dialog and native climate, and Auto to Off
and back through the native hot-water entity were confirmed. Both directions were checked in
MyBuderus. Other modes, circuits and appliances are not confirmed by those tests.

## Published device families and reference inventory

The [Midea Climate Series package](bacon-air-conditioners.md) adds one
native climate entity per identified device, with its offered mode, target,
fan and swing controls. Physical-device confirmation is outstanding.
Each unit also gets two timer numbers and six lifetime energy sensors (the
energy sensors disabled by default, the timers enabled by default); they are
expected to work but untested on a real unit.

Air conditioners that are their own PointT gateway (device type `rac`)
get one climate entity named after the device and, enabled by default,
switches for full power, sleep mode, frost-protection heating and air
purification, the select spot air direction, switch-on and switch-off
timers, the schedule switch, the active schedule select and the button to
end a temporary override. The schedule sensor of each program (the target
of the action `set_switch_points`) is enabled where the program is
writable. Only solar operation is disabled by default: the diagnostic
binary sensor and, where the unit reports it writable, the switch.
Unique IDs follow `<gateway>:airConditioning:<path>`
(`<gateway>:airConditioning:climate` for the climate entity,
`<gateway>:pv:enable` for the solar state). Expected, untested on a real
installation; see [air conditioners on a PointT gateway](pointt-air-conditioners.md).

The [Midea/RWH water-heater package](bacon-water-heaters.md) adds one
native water heater per identified device and optional read-only status
indicators. Physical-device checks and additional actions remain open.

The [Bacon foundation](bacon-connection.md) adds a separate
diagnostic connection entity for each explicitly selected additional cloud
device. Measurements and controls depend on the implemented family adapter.
The [Air-family fans](bacon-air-purifiers.md) and
[Dry-family dehumidifiers](bacon-dehumidifiers.md) are included as well;
physical checks remain open.

This list documents the state observed on a real installation on
August 16, 2026. The integration creates entities dynamically, so other systems may expose
more, fewer, or different entities.

`{hc}`, `{dhw}`, and `{hs}` represent the heating circuits, domestic-hot-water
circuits, and heat sources that were actually discovered. The corresponding
name group is created for every additional circuit. The entities of each
PointT heating gateway remain on one shared appliance device and use their
group as a display-name prefix. Separate cloud appliances and wallboxes keep
their own device identities.

Generated group and entity names follow the **system language** configured in
Home Assistant. For example, the same entity appears as **System – System
type** in English and with its translated name in other supported languages.
User-defined names such as **Upper floor** are not translated. Names that were
manually changed in Home Assistant also remain unchanged.

All entity and device names follow the system language, including the
readings only the local access provides. State texts (for example "Heating"
or "Off") follow the language of your user profile instead, so a profile in
another language than the system shows names and states in two languages. To
change the system language, open **Settings → System → General → Language**;
the names change after a restart of Home Assistant, the entity IDs stay.

### Entity IDs follow the names

Home Assistant makes the entity ID of a new entity from its device name and
its name and keeps it afterwards. A new installation gets the entity IDs of
the current names; before 0.9.3 a renamed control or reading kept the entity
ID of its earlier name (for example
`number.…_hc_1_boost_duration` for *Heating circuit 1 – Boost duration*, now
`number.…_heating_circuit_1_boost_duration`).

An existing installation gets the same entity IDs once, at the first start
with 0.9.3 or later: every entity whose entity ID is still exactly the
one Home Assistant made from its name of before (with the device name and,
where Home Assistant put it there, the area in front, and with its number such
as `_2`) moves to the entity ID of its current name, disabled entities
included. Where the integration names the device differently now, the new
device name comes with it. The registry entry stays the same, so settings,
area, history and long-term statistics move with the entity. An entity ID you
set yourself stays, and so does an entity ID whose new one another entity
already has or already has a history or statistics of its own (for example
of an entity removed earlier; Home Assistant does not merge two histories). A
repair notice lists every change (old → new) and, separately, every entity ID
that stayed because its new one is taken; with more than 50 entries a notice
comes in numbered parts. Automations,
scripts, dashboards and templates that use an old entity ID need the new one.
Home Assistant does not update the Energy dashboard when an entity ID
changes: choose the energy sources and devices with a changed entity ID there
again; their history and statistics stay.

The change runs once per config entry. Entities that come back within 30 days
of that start (for example after a cloud outage) follow as well; after that
nothing changes any more. Cloud readings that got their name after 0.9.3
(before, disabled readings without a name, such as the target supply
temperature of a heating circuit) keep their entity ID, also within these 30
days. An entity ID made from a name in another language than the one Home Assistant uses now stays, as Home Assistant only keeps the
name of the last start.

The live comparison on August 16, 2026 processed all 94 reference-advertised
readable resources without parser errors. The final entity count is dynamic
and also includes any available documented status paths that the gateway does
not advertise in that tree.
Measurements, states, energy counters, and long-term values useful in daily
operation are enabled by default. Technical, sensitive, and control-duplicate
sensors are created disabled by default. The everyday
controls are enabled by default as well (boost, cooling and season settings,
silent mode, pool, hybrid strategy and tariff optimisation, the modes and
levels of iCom systems on an EMS1 or CAN bus (the levels of the permanent
modes `frost`, `low` and `high` only on a circuit without `day` and
`night`), WDDW2, the room controller's
fireplace, absence and window settings, air conditioner functions, wallbox
charging); installer and expert settings (heating curve and supply limits,
valve calibration, hydraulic balancing, offsets, energy prices and tariff
setpoints, wallbox load management) stay disabled. An existing installation
gets these controls enabled once with the update to 0.9.3, unless you
disabled them yourself; with "Enable newly added entities" switched off for
the entry, nothing changes. Unknown manufacturer extensions
appear only in redacted diagnostics. Ten readable leaf resources intentionally
have no entity because they contain private data, licensed content, or purely
internal values. PointT returned HTTP 403 for another 49 gateway-referenced
paths; the cloud does not expose their content, so they cannot be offered as
entities.

Cumulative energy entities use the Home Assistant state class
`total_increasing`, except calculated environmental energy and the produced
heat or cooling, which use `total`. The environmental energy may decrease when
the source counters update at different times. The produced heat falls briefly
while the heat pump defrosts, because defrosting takes heat back from the
heating water; I observed drops of up to about 1 kWh within a few minutes on a real
installation, through the cloud and the local access alike. Such a decrease
must not start a new meter cycle, and Home Assistant records it as a small
negative amount: the energy dashboard can show small negative hourly values of
the produced heat during defrosting. If a `total_increasing` counter drops to a lower
non-negative value after a reset or device replacement, Home Assistant treats
this as a new meter cycle, not negative consumption. For the `total` entities,
such a reset appears as one large negative amount in the long-term statistics
and has to be corrected there. For every energy collection (paired counters
shown from either access, and also a heat source's own
collection such as the heat pump of a hybrid system and the pool collection), a
drop of more than 10 % within one source is shown only once it has lasted 15
minutes over at least three readings of that source, so short low or zero
readings never count as a new meter cycle (see [source selection](source-selection.md#counters)). The
integration does not alter the measurement otherwise, but records detected
drops anonymously as `energy_counter_resets_detected` in diagnostics;
decreases of the produced heat during defrosting appear apart as
`produced_heat_decreases_detected`.

## Meaning of writeability columns

- **PointT reports writable** describes only the cloud resource metadata. It
  does not prove that writing is safe on every system.
- **Controllable in HA** describes the current integration behavior. A safe
  user setting is exposed as a control only when path, data type, write flag,
  and advertised enum options or numeric limits form a valid contract.
  Different devices and circuits can expose different subsets and new codes.
- The confirmed installation reports 24 writable resources. Twenty are represented
  as readable entities. Sixteen settings have an explicitly validated Home
  Assistant control; administrative values remain locked.
- The sensor of a value that also has a control on the same
  device has *(state)* after its name (German *(Status)*), so that both can be
  told apart; its entity ID and a name you set yourself stay (see
  [heating controls](heating-controls.md)).

## Maturity and default activation

| Maturity | Meaning | Home Assistant representation |
|---|---|---|
| `observed` | Seen in the resource tree, but its meaning is not sufficiently established | A single number, a text with declared values or a true/false value: read-only diagnostic sensor, disabled by default; anything else: no entity, redacted diagnostics only |
| `understood` | Type and functional meaning established | Entity possible; default activation follows the user relevance described below |
| `verified` | Sufficiently confirmed for normal display | Read-only entity, enabled by default |
| `write_verified` | Write and read-back confirmed on real equipment | Control entity; default activation follows user relevance |

Heating-circuit operation mode, Silent Mode, auxiliary-heater operation mode,
and maximum supply temperature have been write-confirmed on a real
installation. Other released controls use the same tested write/read-back service and
are additionally constrained by current gateway metadata. Their individual
effects have not all been tested on physical equipment.

Before any change of a control, the integration reads that setting from the
gateway once more and checks value, limits, options and the in-use, available
and writable flags on that fresh reading, not on the last poll. If the reading
fails or no longer allows the change, nothing is sent. Otherwise exactly one
request is sent, followed by the read-back, without an automatic retry.

Default activation is defined explicitly:

- **Enabled:** temperatures and operating states, all available energy
  counters, starts, operating hours, TC3, system pressure, the derived pressure
  status, and released everyday switches, number controls, and selects.
- **Disabled:** serial number, gateway ID, country, detailed system
  information, individual raw software-update fields, technical device and
  configuration values, the installer-level maximum-supply-temperature
  control, and read-only sensors whose value is already represented by a
  control.
- **Controls:** a control is enabled when it is part of
  everyday operation (a setting for the user of the system rather than for
  the installer, or confirmed on a real installation) and a wrong value
  carries no high risk. Installer and expert settings, safety
  functions and settings whose meaning is unclear stay disabled: the heating
  curve and the supply limits, the maximum supply temperature, valve
  calibration, hydraulic balancing, temperature offsets, energy prices and
  tariff setpoints, the open window detection of a heating circuit, wallbox
  load management and the WDDW2 power, safety temperature and system of
  units. An existing installation gets the newly enabled controls once with
  the update to 0.9.3: only entities the integration had disabled are
  enabled, an entity you disabled yourself stays disabled, and with "Enable
  newly added entities" switched off for the entry nothing changes. A control
  you disable afterwards stays disabled.
- **Disabled depending on the system:** entities that only
  repeat another one on this system. With exactly one heat source, the
  total starts (`/heatSources/numberOfStarts`) and the heat source total
  operating time (`/heatSources/workingTime/totalSystem`) are the counters of that heat
  source, which stay enabled. On a heat pump (it reports a heat pump type)
  without a second heat source or a hybrid manager, the burner status
  (`/heatSources/flameStatus`) follows the compressor. With a second heat
  source or on a boiler they stay enabled. This applies only when an entity
  is first created: an existing entity keeps its setting, enabled or
  disabled.
- **Disabled, diagnostic:** resources the integration does not know yet. Every
  one with a single readable value becomes a sensor named after its path: a
  number with its unit (an unknown unit is not shown), a text with declared
  values as a state, true/false as on/off. Such a sensor is never a control,
  also when the resource is writable, and needs no additional request. It
  keeps its unique ID when a later version knows the resource. A known
  resource in a shape its rules do not expect still shows no value, so its
  entity keeps its unit and statistics.
- **Text without declared values:** on every gateway in the cloud except an
  iCom gateway (for example a K30/K40 or an MX300) and on a room controller
  (see [room controllers](room-controllers.md)), a disabled diagnostic sensor
  shows the text as reported: a line break or tab as a space, without control
  characters, at most 255 characters (a longer text shows its first 255; an
  empty text: unknown); on and off (also true and false) show translated,
  every other text (such as start, stop or active) as reported. A text below
  a further part of its path whose name another value of the same circuit or
  device has, whether that value can be read at the moment or not, gets that
  part in front of it (for example *Thermal Disinfect – State* in a hot water
  circuit); a text directly at the circuit or device keeps its name. A path
  that names a secret, a code, an identifier, a person, contact or network
  data in any spelling (also lower case, compound or plural, such as
  `userpassword`, `accessTokens`, `pincode`, `setupCode`, `accesspointid`
  or `contactName`) gets no such sensor. A path that ends in a state, status,
  mode, type or version, or names a product, model, type or time zone (such
  as `authState`, `simMode` or `productName`), keeps its sensor. The
  gateway clock and the holiday periods have functions of their own and get no
  such sensor; on an iCom gateway such text gets no entity.
- **No entity:** Wi-Fi network names and lists, identifiers, license text,
  credentials, names, lists, structures and configuration that feed other
  features.

Example of an avoided duplicate: **Heating circuit 1 – Manual setpoint** is
available as an active number control. The additional read-only sensor for the
same PointT path remains disabled by default.

Open a disabled entity under **Settings → Devices & services → Entities** to
enable it. An entity deliberately enabled by the user is not disabled again by
an integration update.

**After an update:** Home Assistant applies the default of an entity only when
it first registers it. An entity the integration created disabled is
therefore enabled by an update once its default becomes enabled, before the
entities are added (for example the power demand of the room controllers).
This never happens to an entity you disabled
yourself, and nothing is enabled while **Enable newly added entities** is
switched off in the system options of the entry. An update never disables an
entity whose default becomes disabled; it stays as it is.

## Polling rules

| Group | Frequency | Content on the confirmed installation |
|---|---:|---:|
| Live values | 60 seconds | Dynamic operating states and measurements |
| Notifications | 5 minutes normally; 60 seconds while a fault is active (cloud-friendly: 120 seconds) | 4 aggregate entities when supported |
| Settings | 5 minutes | 19 entities |
| Energy | 5 minutes | up to 15 entities |
| Long-term values | 15 minutes | Starts, operating times, and slow measurements |
| Hourly values | 1 hour | iCom tariff state, lists without an entity, readings with an unexpected type or unit |
| Static | at startup only | 20 known possible entities |

Due groups are combined into batch requests of no more than 30 resources.
HTTP 429 pauses further requests temporarily. Successful partial values and
the most recent valid state are retained during partial failures.

A valid read-only `/devices/{reported-id}/productName` or
`/heatSources/numberOfRefrigerantCircuitsInstalled` is read successfully once
per integration load, with delayed recovery after temporary failures. Existing
diagnostic sensors keep their IDs, names and enable/disable choices; new
supported sensors can appear on recovery. These resources no longer belong to
the 15/30-minute slow group after a valid response. Administrative supplementary
leaves create no entities. The complete path list, exceptions and timing are
documented in [Request behavior and recovery](request-behavior.md).

## Optional request diagnostics

The following integration-wide entities are created once per config entry and
are disabled by default. They are not assigned to an individual gateway,
because their values cover every gateway selected for that account.

| Entity | HA type | Value | Default | Additional cloud requests |
|---|---|---|:---:|:---:|
| Cloud requests total | Diagnostic sensor, state class `total` | Actual HTTP attempts since the integration started | Disabled | None |
| Cloud requests – last hour | Diagnostic sensor | Actual HTTP attempts in rolling minute buckets | Disabled | None |
| Cloud response time – last hour | Duration diagnostic sensor | Average successful response time; p95, maximum, latest, and sample count as attributes | Disabled | None |

Before 0.9.0 these sensors were named "PointT API requests total",
"PointT API requests – last hour" and "PointT API response time – last
hour". Existing sensors keep their entity IDs (for example
`sensor.pointt_api_requests_total`) and a name you set yourself; only new
installations get entity IDs from the new names.

Bulk calls, single reads, fallback reads, writes, and retries are counted by
the HTTP transport. A retry therefore adds another request. The full sanitized
recent-attempt list is available in downloaded Home Assistant diagnostics, not
as entity attributes. See [Diagnostics and request metrics](diagnostics.md).

These sensors check their values once a minute and write a
new state only when a shown value changed, at most once per minute; the last
counts are written when Home Assistant stops. The observation time and the
per-category counters (by category, method, type, status and outcome) are
shown as attributes but not recorded, which keeps the database
much smaller. The total request sensor starts again at zero with each start
of the integration; its `last_reset` is that start, so its statistics do not
treat the new start as a drop.

## Gateway reachable

Each gateway has a diagnostic binary sensor **Gateway reachable** (device class
connectivity, unique ID `<gateway>:gateway_reachable`). It is
enabled by default: it only shows a state, sends no request of its own and
writes nothing, like the other status sensors that are enabled by default. Its
purpose is an alert when a gateway hangs, without relying on other entities
turning `unavailable`.

| Access | On | Off | Unknown |
|---|---|---|---|
| Cloud | the last refresh got readings of the gateway | the cloud did not answer usably: a gateway or PointT error, a timeout, no answer, or the protection pause after repeated errors | the sign-in service did not answer, a new sign-in is required, a rate-limit pause, or the cloud access is stopped or not in use |
| Local | the local access is ready (after a pause: once the gateway answered a read again) | it is paused or unavailable | it is starting, needs a new token or must confirm a changed certificate, or there is no local access |

With both accesses the sensor is on when either one answers, otherwise off when
either one does not answer, otherwise unknown. The attributes `cloud` and
`local` show the state of each access (cloud: `reachable`, `not_answering`,
`sign_in_unavailable`, `sign_in_required`, `paused`, `not_in_use`; local:
`ready`, `not_ready`, `starting`, `certificate_changed`, `paused`,
`sign_in_required`, and `not_in_use` when there is no local access), and
`cloud_failure` the category of the last failed cloud refresh while the
cloud does not answer. While a K40/MX400 local access pauses,
`local_pause_reason` tells why: `rate_limited` (the gateway asked for a pause,
HTTP 429), `service_unavailable` (a server error), `connection` (no
connection or no answer in time) or `failure` (any other). The sensor never
turns `unavailable` itself.

It shows the strict state of the last cycle. Other entities keep their last
values over a failed refresh for a few minutes (see
[a short cloud blip](reading-validity.md#a-short-cloud-blip)); this sensor turns
off at once, so an automation should wait, for example with `for: "00:10:00"`.
A sign-in service that does not answer leaves it on unknown, not off, because it
says nothing about the gateway.

What the cloud reports for a gateway that does not answer: the readings of the
gateway come back as server errors (for example HTTP 504 for each reading of a
request) or the request times out; the sensor goes off from these. There is no evidence so far
that the cloud keeps answering with old values for a gateway that hangs, so this
case is not detected; if it happens, send the diagnostics file before restarting
the gateway.

## Local access: load of the read tracks

<a id="local-access-load-of-the-read-tracks"></a>

Each gateway with a running K40/MX400 local access has six diagnostic sensors
that show how busy its two read tracks are (see
[local polling](local-polling.md)): the **signal track** reads the controller
signals one after the other, the **data point track** every other reading.

| Sensor | Unit | Unique ID |
|---|---|---|
| **Local access – Signals load** | % | `<gateway>:local_signals_load` |
| **Local access – Signals response time** | ms | `<gateway>:local_signals_response_time` |
| **Local access – Signals read spacing** | ms | `<gateway>:local_signals_read_spacing` |
| **Local access – Data points load** | % | `<gateway>:local_data_points_load` |
| **Local access – Data points response time** | ms | `<gateway>:local_data_points_response_time` |
| **Local access – Data points read spacing** | ms | `<gateway>:local_data_points_read_spacing` |

- load: the read starts per minute the plan of the track needs (60 divided by
  the interval of each reading it reads regularly, with the interval that
  applies now) times the time one read occupies the track, over the 57 seconds
  of a minute in which reads start. A read occupies its track for the current
  read spacing or, when longer, for the average time its last 32 reads took
  from their start until Home Assistant had handled their result. The data
  point track may also borrow the slot of the idle signal track, so half of
  the time the signal track leaves free counts for it as well (see
  [local polling](local-polling.md)). Not capped: above 100 % the plan of the
  track no longer fits into the time it can use and its readings arrive later
  than their interval; while the latency brake is active, single values can
  come a few seconds late also below;
- response time: the average gateway time of the last 32 reads of the track,
  from sending the request until the answer arrives (unknown before the first
  answer);
- read spacing: the current spacing between two starts of the track: that
  average plus half of it, at most 100 ms more, and at least 100 ms; doubled
  while the latency brake is active, at most 1 s.

By calculation, the reference plant (57 signal reads a minute at 360 ms,
50 data point reads at 31 ms) shows about 46 % signal load at a read spacing
of 460 ms and about 9 % data point load at 100 ms. With the end-to-end times
of a typical Home Assistant host, a simulation gives about 62 % and 21 %.

The sensors are disabled by default, have no attributes and send no request.
They are worked out once a minute and written only when their value changed;
a start or stop of the local access is shown at once. They are created once a
local access runs and are unavailable while it does not run; a gateway without
a K40/MX400 local access (also one with an iCom local access) does not get
them. After the local access is removed, they stay registered and unavailable;
they are removed only when you confirm it in the repair notice
[Entities without a source can be removed](#entities-without-a-source). The [diagnostics](diagnostics.md) report the same figures
under `read_load`.

## Faults and notifications

Fault entities are created once per gateway and become available when at least
one supported PointT current-notification source is found. They summarize the
active list and do not create an entity for every possible manufacturer code.

| Entity | HA type | Source | Default | Polling |
|---|---|---|:---:|---:|
| System fault | Problem binary sensor | `/notifications` and supported component fault resources | Enabled | 5 min; 60 s while a fault is active |
| Active faults | Sensor | Normalized active fault list | Enabled | 5 min; 60 s while a fault is active |
| Active notifications | Sensor | All normalized current notifications | Enabled | 5 min; 60 s while a fault is active |
| System notifications | Event entity | `appeared` and `resolved` lifecycle transitions | Enabled | event driven from each poll |

Warnings and maintenance messages contribute to **Active notifications** but
do not by themselves activate **System fault**. Unknown classifications are
treated conservatively as faults. A missing entry is considered resolved only
after two complete successful reads; a timeout, rate limit, malformed entry,
or partial batch response never clears an existing fault. During a short
cloud outage the entities keep the last confirmed state for a limited time
(see [faults](faults.md#timing-and-reliability)).

The integration persists only the normalized active baseline needed to avoid
duplicate events after a Home Assistant restart. No raw cloud response is
stored. Timestamps marked `home_assistant_observed` are observation times and
must not be confused with the exact start or end time shown by the appliance.

## Holiday periods

Holiday support is optional and is created only when the gateway returns at
least one of the documented PointT resources. It is deliberately separate from
`/system/awayMode/enabled`.

| Entity | HA type | PointT resource | PointT reports writable | Controllable in HA | Polling |
|---|---|---|:---:|:---:|---:|
| Holiday mode active | Binary sensor | `/holidayMode/activeModes`, with validated-period fallback | No assumption | No | 5 min; 10 min with cloud-friendly profile |
| Holiday mode active (per heating and hot water circuit) | Binary sensor | `/heatingCircuits/{hc}/holidayMode/activated`, `/dhwCircuits/{dhw}/holidayMode/activated`, `/holidayMode/activeModes`, holiday periods and their circuits | No assumption | No | 5 min; 10 min with cloud-friendly profile |
| Holiday active (device report) (per heating and hot water circuit, disabled) | Diagnostic binary sensor; on for `hmN` or `on`, off for empty or `off`, otherwise unknown; *Holiday mode active* stays the main display | `/heatingCircuits/{hc}/holidayMode/activated`, `/dhwCircuits/{dhw}/holidayMode/activated` | No | No | as offered by the cloud; with a local iCom access 15 min |
| Off during holiday (calculated) (per heating and hot water circuit that reports its holiday, disabled) | Diagnostic binary sensor; on when the circuit follows a holiday slot whose mode for it (`hcMode` or `dhwMode`) is `off`, off outside a holiday or with another mode, otherwise unknown; a heating circuit has the attribute `cooling_off` (cooling is always off during a holiday) | `/heatingCircuits/{hc}/holidayMode/activated`, `/dhwCircuits/{dhw}/holidayMode/activated`, `/system/holidayModes/hmN/hcMode`, `/system/holidayModes/hmN/dhwMode` | No | No | as the readings it is calculated from |
| Next holiday | Timestamp sensor | `/holidayMode/list`, `/holidayMode/configuration` | No assumption | No | 5 min; 10 min with cloud-friendly profile |
| Holiday periods | Calendar | `/holidayMode/list`, `/holidayMode/configuration`; writes use `/holidayMode[/<id>]` | Capability-dependent | Create, edit, delete when safely advertised | 5 min; 10 min with cloud-friendly profile; immediate read-back after writes |

The calendar supports multiple periods. PointT timestamps retain their offset;
naive timestamps use the gateway time zone where available and otherwise the
Home Assistant time zone. Invalid or incomplete periods are ignored
individually, so one malformed entry cannot hide the valid entries. Date-only
end dates are treated as inclusive.
**Holiday mode active** counts entries of the form `hmN` in
`/holidayMode/activeModes` (holiday N) as active, and also a clear on value:
`on`, `active`, `enabled`, `running`, `true` or `1` (letter case, spaces,
hyphens and underscores do not count), the value true and a number other than
0. An empty entry, a known off value (for example `off`, `inactive` or
`false`), the value false or 0 means no holiday is active. Any other entry
alone makes the state unknown instead of on; then the holidays running now
decide.

Each heating and hot water circuit a holiday can apply to (iCom: circuits
with their own holiday state or offered by a slot; K30/K40: the circuits the
holiday configuration offers; never ventilation) gets its own **Holiday mode
active** binary sensor on its circuit, enabled by default. Its state follows
the circuit's own holiday state where the gateway reports one (`hmN` on,
empty or `off` off, anything else unknown), then the active holidays named
by `activeModes` and the circuits assigned to them, then a holiday running
now and assigned to the circuit. A complete list without such a holiday
means off; otherwise the state is unknown. Its attributes `start` and `end`
name the holiday that applies. The circuits of K30/K40 holidays are taken
from their assignments. With an HMI800 HP Light only heating circuits get a
sensor, and any running holiday applies to them (expected, untested).

The **Next holiday** sensor shows the start of the current or next period on
the device page. Its attributes contain the end, whether the period is
currently active, and whether it is an all-day period.

Create, edit, and delete actions appear only when the list and configuration
resources are current and the schema is fully understood. Editing in the
calendar preserves all PointT behavior fields and changes only dates and the
supported cloud name. New periods use the standard defaults for affected
circuits and holiday behavior. Recurrence, descriptions, and locations are not
supported.

The integration's **Configure** dialog edits the PointT-specific fields that
the standard Home Assistant calendar cannot display: circuit assignments,
heating mode, hot-water mode, ventilation mode, thermal disinfection, and the
constant temperature. Both fields and choices are derived dynamically
from `/holidayMode/configuration`; unsupported choices are omitted. Every
mutation is sent once and requires a confirmed list read-back. Home Assistant
diagnostics contain only resource support, write availability, and parser
counters—not holiday dates, names, or raw configuration data.

## Gateway and system

| Entity | HA type | PointT resource / subvalue | PointT reports writable | Controllable in HA | Polling |
|---|---|---|:---:|:---:|---:|
| Brand | Diagnostic sensor | `/gateway/brand` | No | No | startup only |
| Serial number (disabled) | Diagnostic sensor | `/gateway/serialId` | No | No | startup only |
| Gateway ID (disabled; the value is the gateway number) | Diagnostic sensor | `/gateway/uuid` | No | No | startup only |
| Date and time | Diagnostic sensor | `/gateway/dateTime` | No | Only with the action **Set gateway clock** where the gateway reports the clock as writable (expected, untested; see [heating controls](heating-controls.md#gateway-readings-update-and-clock)) | 15 min |
| Software family | Diagnostic sensor | `/gateway/swPrefix` | No | No | startup only |
| Data processing status (disabled) | Diagnostic sensor | `/gateway/dataProcessing/status` | No | No | startup only |
| Time zone | Diagnostic sensor | `/gateway/tzInfo/timeZone` | Yes | No | 5 min |
| Time zone (selection; disabled; only where the gateway reports the time zone writable; its reading beside it is then named *Time zone (state)*): the values the gateway lists, otherwise the time zone names Home Assistant knows. A choice writes the name once and reads it back; the holidays and time programs then read their times in the new zone. Expected, untested | Select, configuration | `/gateway/tzInfo/timeZone` | Yes | Yes | 5 min |
| Automatic updates, Last update check, Last update (disabled) | Diagnostic sensors | `/gateway/update/enabled`, `lastCheck`, `lastUpdate` | No | No | 15 min |
| Automatic gateway updates (switch; disabled; only where the firmware update list reports the setting changeable; see [firmware update](#firmware-update)) | Switch, configuration | the firmware update list of the cloud, no resource path | — | Yes | with the firmware update list |
| Start gateway update (button; disabled; available only while an update is offered; see [firmware update](#firmware-update)) | Button, configuration | `/gateway/update/triggerRequest` | — | Yes | — |
| LED switch-off time (disabled; only on gateways that report it). Where the gateway reports it writable, also a number (*Configuration*, disabled) within the limits and step it reports, without limits 0 to 180; the unit only as reported. Expected, untested | Diagnostic sensor; number | `/gateway/leds/inactivityTimeout` | Where reported | Where writable | 1 h |
| Wi-Fi signal strength (disabled; in dB or dBm as reported) | Diagnostic sensor | `/gateway/wifi/rssi` | No | No | 15 min |
| Wi-Fi IPv4 address, Wi-Fi IPv6 address, Wi-Fi MAC address (disabled) | Diagnostic sensors | `/gateway/wifi/ip/ipv4`, `/gateway/wifi/ip/ipv6`, `/gateway/wifi/mac` | No | No | startup only |
| Terms of use accepted (disabled; shown only, never written) | Diagnostic sensor | `/gateway/tosAccepted` | Yes | No | startup only |
| System time (disabled; shown only, never written) | Diagnostic sensor | `/system/dateTime` | Yes | No | 15 min |
| Completed setup steps (disabled; the steps as one text, separated by commas; shown only, never written) | Diagnostic sensor | `/gateway/wizardStepsDone` | Yes | No | 15 min |
| Gateway clock deviation (calculated; disabled) | Diagnostic sensor, seconds | `/gateway/DateTime` against the time of Home Assistant | No | No | 15 min |
| Gateway part number (disabled; not without a cloud account) | Diagnostic sensor, text | the part number the cloud keeps for the gateway (`GET gateways/{id}/partnumber`); the last value stays over a restart (expected, untested) | No | No | once per start while enabled; never again after a failed answer |
| Heat pump country (iCom gateway with a heat pump; disabled) | Diagnostic sensor, text | the bus request `/system/busReq?emsData=0804840401` of the gateway, through the cloud; a short text or whole number, otherwise nothing; never in the diagnostics (expected, untested) | No | No | when enabled, then once a day; not while the cloud is paused |
| Software update – current progress | Diagnostic sensor | `/gateway/update/status` → `progress.cur_percent` | No | No | 15 min |
| Software update – current step | Diagnostic sensor | `/gateway/update/status` → `progress.cur_step` | No | No | 15 min |
| Software update – total steps | Diagnostic sensor | `/gateway/update/status` → `progress.nsteps` | No | No | 15 min |
| Software update – progress | Diagnostic sensor | `/gateway/update/status` → `progress.percent` | No | No | 15 min |
| Software update – status | Diagnostic sensor | `/gateway/update/status` → `status.value` | No | No | 15 min |
| System: Software update – status, progress, current and total steps (disabled; where the cloud answers them) | Diagnostic sensors | `/system/update/status` → `status.value`, `progress.*` | No | No | 15 min |
| System: Software update report (disabled; where the cloud answers it): the result of the last update (successful, failed or cancelled); attributes `module_count` and `modules` (at most 8, each with result, previous software version, status code, time and number of log entries). The gateway ID, the module and distribution IDs and the log texts of the report are never shown; the diagnostics leave the report out, and the stored list of discovered readings keeps only the shown fields | Diagnostic sensor | `/system/update/report` | No | No | 1 h |
| Firmware version | Diagnostic sensor | `/gateway/versionFirmware` | No | No | startup only |
| Firmware | Update entity | firmware update list (`firmwareUpdates`, no resource path) | No | No | 10 min after start, then 6 h |
| Hardware version | Diagnostic sensor | `/gateway/versionHardware` | No | No | startup only |
| Current heat demand | Sensor | `/heatSources/actualHeatDemand` | No | No | 60 s |
| Current modulation (on some boilers above 100 %; on a heat pump the app calls it *Compressor power*) | Sensor | `/heatSources/actualModulation` | No | No | 60 s |
| Central heating status | Diagnostic sensor | `/heatSources/chStatus` | No | No | 60 s |
| Compressor status (with a local access also from the refrigerant circuit status, see [observation pairs](observation-pairs.md#verified-pair-catalog)) | Sensor | `/heatSources/compressor/status` | No | No | 60 s |
| Compressor electric power (only where the cloud answers it; with a local access the existing local entity of the same name stays, and cloud and local reading are a [pair](observation-pairs.md#verified-pair-catalog): **Use local values for existing entities** decides which one it shows) | Sensor, W | `/heatSources/compressor/powerElecActual` | No | No | 60 s |
| Auxiliary heater power (only where the cloud answers it; with a local access as above; calculated by the controller, not measured, see [Auxiliary heater values are calculated](#auxiliary-heater-values-are-calculated)) | Sensor, W | `/heatSources/eHeater/powerElecActual` | No | No | 60 s |
| Auxiliary heater modulation (only where the cloud answers it in %; not every gateway firmware does, K40 gateways with firmware 16.00.01 do) | Diagnostic sensor, % | `/heatSources/additionalHeater/powerElecActualModulation` | No | No | 60 s |
| Primary supply temperature (TC1) (K30/K40 in the cloud; enabled, and enabled once on an installation that had it as a reading disabled by the integration, unless *Enable newly added entities* is switched off; the marker 32768 of a short-circuited sensor shows unknown; reported in a unit that is no temperature (for example %), it stays an unnamed, disabled diagnostic reading under the same entity ID; with a local access the existing local entity stays, and the cloud reading is its second source with the two disabled diagnostic entities "(local)" and "(cloud)", see [source selection](source-selection.md)) | Sensor, °C | `/heatSources/additionalHeater/flowTemp` | No | No | 60 s |
| Fallback operation (as above; the text as reported) | Diagnostic sensor | `/heatSources/fallbackOperation/status` | No | No | 60 s |
| Hybrid control type (disabled; as above; the text as reported) | Diagnostic sensor | `/heatSources/hybrid/controlType` | No | No | 15 min |
| Low loss header temperature (as above; °C) | Diagnostic sensor, °C | `/heatSources/hybrid/llhTemperature` | No | No | 60 s |
| Outdoor unit system pressure (as above; a pressure unit) | Diagnostic sensor, bar | `/heatSources/hybrid/oduSystemPressure` | No | No | 60 s |
| Primary pump modulation (the pump at the heat source of an iCom heat pump; with an iCom access also read locally where the cloud refuses it) | Diagnostic sensor, % | `/heatSources/CHpumpModulation` | No | No | 60 s |
| iCom readings the cloud refuses (#157): read by a local iCom access where the cloud's discovery refused them (403, 404) or never reached them, for the entity the cloud's reading would have (same unique ID; a cloud that answers later continues it); a system without a cloud reads them with its tree. Enabled: *Pump modulation* (per heating circuit, %), *Heat source supply temperature* and *Heat source supply setpoint* (°C), *Low loss header temperature* (`/system/sensors/temperatures/switch`, °C), *Circuit status* (per heating and hot water circuit, the text as reported), *Operating time* (per hot water circuit), *Heating operating time* and *Auxiliary heater operating time* (minutes shown in hours, growing totals), *Water flow* (per hot water circuit, L/min). Expected, untested with values on a real installation | Diagnostic sensors | `/heatingCircuits/<hc>/{pumpModulation,status}`, `/heatSources/{applianceSupplyTemperature,supplyTemperatureSetpoint}`, `/system/sensors/temperatures/switch`, `/dhwCircuits/<dhw>/{status,workingTime,waterFlow}`, `/heatSources/workingTime/{centralHeating,secondBurner}` | No | No | local: 2 min (measured values), 5 min (texts, operating times); 15 min while only disabled entities show it and no calculated value uses it |
| Further iCom readings the cloud refuses (disabled; as above): *Appliance supply temperature*, *Modulation setpoint* and *Power setpoint* (%), *Fan speed setpoint* (rpm), *Nominal heating power* and *Nominal hot water power* (kW), *Chimney sweeper mode*, a heat source's own *Modulation* and *Heat source active*, *Fast heat-up factor* (%) and *Room setpoint temperature* (°C) per heating circuit, *Minimum outdoor temperature* (°C), *System variant* and *Energy monitoring consumption* (kWh, a recording set on the appliance, no growing total). Settings among them are shown only, never changed. No entity: access data; the lists `delayTimer` and `hs1/info` themselves (their number of entries: see [heat sources](#heat-sources)); the other energy monitoring settings below | Diagnostic sensors | `/system/appliance/actualSupplyTemperature`, `/heatSources/{burnerModulationSetpoint,powerSetpoint,fanSpeed_setpoint,nominalCHPower,nominalDHWPower,ChimneySweeper}`, `/heatSources/<hs>/{actualModulation,flameStatus}`, `/heatingCircuits/<hc>/{fastHeatupFactor,temperatureRoomSetpoint}`, `/system/{minOutdoorTemp,systemType}`, `/heatSources/energyMonitoring/consumption` | No | No | local: 15 min; enabled 2 min (measured values), 5 min (texts, settings, the consumption) |
| Named iCom readings (#166; before 0.9.4 disabled readings without a name, such as *Supply Temperature Setpoint*; the entity IDs stay). Enabled: *Supply temperature setpoint* per heating circuit (°C; the states `off_heat` and `off_cool` of a circuit switched off show unknown with `reported_state: off`), *Hot water temperature 2* (°C, the second hot water sensor of a boiler), *Heat source current power* (kW, the total; with a single heat source the same as its own *Current power*), *Current heating power* and *Current hot water power* (kW) and *Heat source flue gas temperature* (°C, beside the system's flue gas reading; `open` and `short` of its state list show unknown). An installation that had one of these disabled by the integration gets it enabled once with the update to 0.9.4, unless *Enable newly added entities* is switched off; one you disabled stays so. Disabled, with an unclear meaning and named after the path, shown in their unit only: *Burner power setpoint* (kW), *Gas air pressure* (Pa, also below 0), *Energy monitoring tank level*, *minimum tank level* and *maximum tank level* (kWh, no growing total), *Energy monitoring correction factor* (no unit) and *Energy monitoring start time* (the text as reported); where the appliance reports them writable with both limits, the tank values, the consumption and the correction factor are also numbers (*Configuration*, disabled; see [heating controls](heating-controls.md#fuel-tank-and-energy-monitoring)). Settings among them are shown only, never changed. Shown where the cloud offers them; with a local iCom access also read locally where the cloud refuses them (as above), and a system without a cloud reads them with its tree. Expected, untested with values on a real installation | Diagnostic sensors | `/heatingCircuits/<hc>/supplyTemperatureSetpoint`, `/heatSources/{actualPower,actualCHPower,actualDHWPower,chimneyTemperature,burnerPowerSetpoint,gasAirPressure}`, `/heatSources/energyMonitoring/{tankLevel,minTankLevel,maxTankLevel,correctionFactor,startDateTime}`, `/system/sensors/temperatures/hotWater_t2` | No | No | 60 s, like a circuit's supply temperature (the energy monitoring values: 15 min); local: 2 min (enabled; the energy monitoring values 5 min), 15 min (disabled) |
| System sensors of an iCom system, named like in the app: *Flue gas temperature (system sensor)* and *Return temperature (system sensor)* (told apart from the heat source's flue gas and return temperature), *Supply temperature T1* and *Supply setpoint T1*. An existing installation keeps their entity IDs | Sensors | `/system/sensors/temperatures/{chimney,return,supply_t1,supply_t1_setpoint}` | No | No | 60 s |
| Installer access, Installer write access, Logging accepted (iCom gateway, local access) | Diagnostic sensors, on or off (also when reported in capitals or as true or false), any other value as reported; only shown, `/gateway` is never written; approvals of service companies stay in the app | `/gateway/instAccess`, `/gateway/instWriteAccess`, `/gateway/logging/userAcceptance` | No | No | local: 15 min |
| Power constraint states (only where the cloud answers them): the domains a power limitation affects and every other power constraint state, with the names, states and defaults of the same [local readings](#readings-only-the-local-access-provides) (silent mode and utility power block enabled, all others disabled; the meaning of the states is expected, untested on a real installation); with a local access the existing local entity stays and the cloud reading is its second source | Sensor, state | `/system/powerConstraints/affectedDomain/…`, `/system/powerConstraints/…/status` | No | No | 60 s (`…/status`), 15 min (domains) |
| Auxiliary heater status | Sensor | `/heatSources/Source/eHeater/status` | No | No | 60 s |
| Primary auxiliary heater status (only where the cloud answers it; K30/K40 gateways do not, so there is no entity there) | Sensor | `/heatSources/additionalHeater/primary/status` | No | No | 60 s |
| Auxiliary heater operation mode | Diagnostic sensor (disabled) and select | `/heatSources/additionalHeater/operationMode` | Yes | Yes | 5 min; staggered read-back after change |
| Primary auxiliary heater type (disabled) | Diagnostic sensor | `/heatSources/additionalHeater/primary/type` | No | No | startup only |
| Emergency mode | Sensor | `/heatSources/currentEmergencyMode` | No | No | 60 s |
| System supply temperature, with a heat pump *System supply temperature (T0)* | Sensor | `/heatSources/actualSupplyTemperature` | No | No | 60 s |
| Energy management status | Sensor | `/heatSources/emStatus` | No | No | 60 s |
| Heat source active (also exists on boilers) | Sensor; on a heat pump created disabled (see [default activation](#maturity-and-default-activation)) | `/heatSources/flameStatus` | No | No | 60 s |
| Return to the heat source | Sensor | `/heatSources/returnTemperature` | No | No | 60 s |
| Cooling frost protection temperature (as in the app: a minimum temperature against frost on the heat pump's components; whether it is a measured value or a setpoint is not confirmed) | Sensor | `/heatSources/passiveCooling/inflowTemp` | No | No | 60 s |
| PV contact status | Sensor | `/heatSources/pvContactState` | No | No | 60 s |
| Smart Function active | Sensor or binary sensor | `/heatSources/smartFunction/active` | No | No | 60 s |
| Smart Function enabled (disabled); switch **Automatic absence** (configuration; enabled by default) | Diagnostic sensor or binary sensor, and switch | `/heatSources/smartFunction/enabled` | Capability-dependent | Yes, only as text `on`/`off` with write permission (expected, untested) | 5 min; read back after change |
| Standby mode | Sensor | `/heatSources/standbyMode` | No | No | 60 s |
| System pressure | Sensor | `/heatSources/systemPressure` | No | No | 60 s |
| System pressure status (calculated; the three lower limits are enough, the three upper ones count only together; the lower normal limit itself is low; no status while the pressure and its limits report different units) | Derived status sensor | System pressure and `/heatSources/systemPressureRange` | No | No | with system pressure |
| Power limitation total (calculated) (disabled; on a gateway that reports one of its readings) | Binary sensor; on while the power limitation or the power guard is on or a power constraint limits an auxiliary heater or the refrigerant circuit; on a hybrid system the power limitation alone (see [calculated values](calculated-values.md#power-limitation-and-hot-water-state)) | `/system/powerLimitation/active`, `/system/powerGuard/active`, `/system/powerConstraints/affectedDomain/…` | No | No | as the readings it is calculated from |
| Hot water state (calculated) (disabled; on a heat pump system with hot water circuits) | Diagnostic sensor, state: `heating_up`, `on`, `off`, `unknown` (see [calculated values](calculated-values.md#power-limitation-and-hot-water-state)) | `/heatSources/compressor/status`, `/heatSources/Source/eHeater/status`, `/dhwCircuits/{dhw}/charge`, `…/currentTemperatureLevel`, `…/currentSetpoint` | No | No | as the readings it is calculated from |
| Permitted pressure range – high system pressure | Diagnostic sensor | `/heatSources/systemPressureRange` → `highSystemPressure` | No | No | startup only |
| Permitted pressure range – absolute maximum pressure | Diagnostic sensor | `/heatSources/systemPressureRange` → `absoluteHighPressure` | No | No | startup only |
| Permitted pressure range – low system pressure | Diagnostic sensor | `/heatSources/systemPressureRange` → `lowSystemPressure` | No | No | startup only |
| Permitted pressure range – shutdown pressure | Diagnostic sensor | `/heatSources/systemPressureRange` → `shutOfPressureThreshold` | No | No | startup only |
| Permitted pressure range – upper pressure limit | Diagnostic sensor | `/heatSources/systemPressureRange` → `highPressureThreshold` | No | No | startup only |
| Permitted pressure range – lower pressure limit | Diagnostic sensor | `/heatSources/systemPressureRange` → `lowPressureThreshold` | No | No | startup only |
| Away mode | Sensor and switch | `/system/awayMode/enabled` | Yes | Yes | 5 min; read back after change |
| Brand | Diagnostic sensor | `/system/brand` | No | No | startup only |
| Country (disabled) | Diagnostic sensor | `/system/country` | No | No | startup only |
| System information (disabled) | Text diagnostic sensor with module names, versions, and sanitized attributes | `/system/info` | No | No | startup only |
| Heat generator | Diagnostic sensor, enabled (see [heat generator models](#heat-generator-models)) | module list of `/system/info` (cloud) or `/system/basicInfo` (local access) | No | No | with these reads, no own request |
| System bus | Diagnostic sensor | `/system/bus` | No | No | 15 min |
| Season switching | Select | `/system/seasonOptimizer/mode` | Capability-dependent | Yes, with advertised options and write permission | 5 min; read back after change |
| Heating limit outdoor temperature (central, number) | Number control (enabled by default), only with limits | `/system/seasonOptimizer/heatingThreshold` | Yes where reported | Yes (expected, untested) | 5 min; read back after change |
| Cooling start outdoor temperature (central, number) | Number control (enabled by default), only when the path is found | `/system/seasonOptimizer/coolingThreshold` | Yes where reported | Yes (expected, untested) | 5 min; read back after change |
| Current heating/cooling status (disabled) | Diagnostic sensor | `/system/globalSeasonOptimizer/currentMode` | No | No | 60 s |
| iSRC support (disabled) | Diagnostic sensor | `/system/iSRC/supportStatus` | No | No | startup only |
| Outdoor temperature source | Diagnostic sensor | `/system/sensors/temperatures/outdoorTemperatureSource` | No | No | 15 min |
| Outdoor temperature | Sensor | `/system/sensors/temperatures/outdoor_t1` | No | No | 15 min |
| Maintenance request, First maintenance request, Locking fault (enabled; a room controller shows its own maintenance entities instead) | Diagnostic sensor; the maintenance request and the locking fault on or off, the first maintenance request as reported | `/system/appliance/maintenanceRequest`, `/system/appliance/firstMaintenanceRequest`, `/system/appliance/lockingError` | No | No | 15 min |
| System type | Diagnostic sensor; states `heatpump_single`, `heatpump_cascade`, `boiler_single`, `hybrid` (also for `hybman` and `hybridBoiler`) and `ehybrid` for `eHybrid`, a heat pump with an additional heater | `/system/type` | No | No | startup only |
| Variable tariff – support | Diagnostic sensor; states `vta_gateway`, `blocked`, `in_evaluation`, `not_supported`, attributes `offered` and `entries` | `/system/variableTariff/supportStatus` | No | No | startup only |
| Tariff optimization active (iCom) | Diagnostic binary sensor | `/application/tbso/enable` | Yes | No | 1 h |
| SmartGrid optimised hour (iCom heat pump, disabled) | Diagnostic binary sensor, attribute `optimised_hours` | Tariff service `/gservice_tariff/relativePrice/{tariff}` | Yes | No | once a day; after a failure 1 h |
| Tariff number (tariff optimization) (iCom) | Diagnostic sensor, attribute `tariff_selected` (false for 0, 5 or a number outside the limits); a tariff number, not an identifier | `/application/tbso/electricity/tariffID` | Yes | No | 1 h |
| SmartGrid tariff optimization (iCom, disabled) | Configuration switch; on only with a tariff chosen and every heating circuit in `manual` | `/application/tbso/enable` | Yes | Yes | 1 h; read-back after a change |
| SmartGrid price of the current hour (iCom heat pump, disabled) | Diagnostic sensor, attribute `hourly_prices` (not recorded) | Tariff service `relativePrice/{tariff}?recording-type=actual` | Yes | No | once a day while enabled; after a failure 1 h |

**Switches and area actions:** Home Assistant takes every entity without a
category along when you call an action on an area, a floor or a device (for
example a scene "everything off"). To keep such calls from starting the away
or holiday mode, the switches **Away mode**, the hot water **Holiday mode**
(`/system/holidayMode`), the water softener **Holiday mode** and **Temperature
reduction during fault** are configuration entities. Their unique ID, entity
ID, name and enabled state do not change; an existing entity takes the
category when the integration loads. **Extra hot water** and **Pool**
stay as they were, so an area action can still start an extra charge or the
pool heating; a scene should list the entities it means, or exclude these two.

**Automatic absence (smart function):** on a ConnectKey
system that reports `/heatSources/smartFunction/enabled` as writable text
with exactly `on` and `off` (or without a list and a current `on` or
`off`), the switch **Automatic absence** turns it on or off. It is a
configuration entity, enabled by default; a change reads
the value first, is sent once and read back. A boolean or another form keeps the reading only,
which stays as it was. *Expected, untested on a real installation.*

The system-pressure sensor also receives the six validated limits as numeric
attributes with the unit in each attribute name:
`technical_minimum_bar`, `shutdown_pressure_bar`, `normal_minimum_bar`,
`normal_maximum_bar`, `upper_pressure_limit_bar`, and
`absolute_maximum_bar`. The derived state is `critical_low`, `low`,
`normal`, `high`, or `critical_high`; Home Assistant displays translated
states. Attributes and status are created only when all six values are numeric,
finite, non-negative, and plausibly ordered. Systems without complete pressure
range information therefore receive no invented limits.

The iSRC installation status, the iSRC support status and the season
switching shown as a read-only sensor show translated states. Device spellings such as `TIMEOUT`, `SUPPORTED` or
`forcedHeat` become the states `timeout`, `supported` and `forced_heat`; an
unknown value stays as reported. After an update from 0.8.x the state values
of these entities are therefore different: automations and templates that
check the raw values need the new ones.

Three more readings show translated states: the active heat
source of a hybrid system (`/heatSources/hybrid/activeHeatSource`: heat
pump, boiler, both, none, unknown, auxiliary heater, heat pump and auxiliary
heater), the exhaust fan level of a ventilation zone read through the cloud
(the same states as the local fan level: off, fan level 1 to 4, demand) and
the low-noise mode (`/system/lowNoise/mode`, as a sensor and in its
selection: inactive, active (off), active (reduced)). The selection still
sends exactly the code the gateway reports. Two values of the active heat
source change their state: `additionalHeater_only` becomes
`additional_heater_only` and `heatpump_and_additionalHeater` becomes
`heatpump_and_additional_heater`; automations that check these two raw
values need the new ones. The other states stay as reported, and a value
without a translation is shown as reported.

The **system supply temperature** (`/heatSources/actualSupplyTemperature`,
"system supply flow temperature" in the API documentation) is the supply
temperature of the heating system, not necessarily the heat pump's own
flow. On a heat pump with a buffer cylinder it is the flow of the heating
side behind the buffer: during a hot water charge it stayed at about 21 °C
while the heat pump's flow (TC1, *Primary supply temperature (TC1)*) was at
about 52 °C, and in heating it reads a few tenths of a kelvin below TC1. The
controller's Info menu shows it as *Vorlauftemperatur*. The entity is called
*System supply temperature* (*Vorlauftemperatur Anlage*); in a plant with a
heat pump its sensor code *(T0)* is added. The supply temperature of a heating
circuit (`/heatingCircuits/{hc}/actualSupplyTemperature`) keeps its name.

Some K30/K40 gateways report the supply temperature of a heating circuit as
`/heatingCircuits/{hc}/actualSupplyTemp` and answer the usual
`actualSupplyTemperature` with "not found". Both names give the
same *Supply temperature* sensor of the circuit, with the unique ID of the
usual name; a circuit that reports both shows the usual one, never two
sensors. The short name is read only where the circuit lists it. Earlier
versions showed the short name as a disabled diagnostic sensor of its own.
If you switched it on, named it or changed it otherwise, it becomes the
circuit's *Supply temperature* sensor on the first start: its entity ID, your
settings and its history stay. An entry the integration still keeps disabled
is removed, and its value continues in the circuit's *Supply temperature*
sensor. If the circuit also reported the usual name and so already has a
*Supply temperature* sensor, that sensor stays: an entry of the short name
you only switched on is removed, and one you named or changed otherwise stays
without a value until you delete it.

The software update status, the outdoor temperature source, the iSRC
installation status and the variable-tariff support status rarely change.
The last two are read at startup only and the first two
with the long-term values (15 minutes, 30 minutes with the cloud-friendly
profile). Lists and containers
that only reveal new devices, zones, solar circuits or ventilation zones and
give no entity (for example `/devices/list` or `/zones/list`) are read hourly.
On a room controller the zone list is read every five minutes, because it
shows the open window and the standby of each zone.

### Heat generator models

Every gateway with a module list has one diagnostic sensor
**Heat generator** (translation key `heat_generator`). It tells cards and
automations which heat generators the gateway reports: indoor unit, outdoor
unit, boiler, hybrid manager and further cascade stages. The hydraulic card,
for example, can pick a matching drawing from it. The sensor is enabled by
default and belongs to the system device.

The sensor sends no request of its own. It reads the module list that the
cloud (`/system/info`) and the local access (`/system/basicInfo`) already
read, and it writes its state only when what it shows changes. It shows the
product name, the hardware type, the type number and the place of the
modules (see [System components](system-components.md)). Versions are kept
only in the diagnostics and in the private stored row of the plant model,
never in the sensor's attributes or the log; serial numbers are only
compared to leave out a text equal to them and are never shown, stored or
logged by the plant model. Rows without a product name (the gateway, the user
interface) do not count as heat generators; the components among them
appear in `components`.

The unique ID is `<gateway>:heat_generator`. It does not depend on the
position of a module, on the source or on the language, so the entity stays
the same with only the cloud, only the local access, both of them, after a
change between them and after a device exchange. The attribute keys below
are fixed English keys; their values are never translated.

| Attribute | Content |
|---|---|
| state | Product name of the main heat generator: the first module with the role `heat_source`, otherwise `boiler` (reserved, see below), otherwise the first module of the list; at most 255 characters without control characters. Without a module with a product name: the name of the component at the heat generator's place (place 8), see `state_basis` below. `unknown` without either |
| `heat_generators` | One entry per module with `role`, `product_name`, `hardware_type`, `family`, `construction` and `power_kw`, sorted by role and then by product name (at most 16 entries). Cascades and hybrid systems give several entries. |
| `primary` | `family`, `construction`, `power_kw` and `brand_family` of the main heat generator, and `outdoor_power_kw`: the `power_kw` of its outdoor unit (with several outdoor units, for example in a cascade, the first one in the order of `heat_generators`), otherwise `null`; for simple card queries |
| `outdoor_unit` | Product name of the (first) outdoor unit, otherwise `null` |
| `source` | `cloud` or `local`: which access supplied the shown list |
| `table_version` | Version of the model table that interpreted the list |
| `known` | `true` when the model table describes the product of every module |
| `heat_source_type` | `air`, `brine` or `water` from evidence readings, not from the module list (see [Calculated values](calculated-values.md#heat-source-type)); `null` without evidence |

The roles are `heat_source`, `boiler`, `outdoor_unit`, `hybrid_manager` and
`other`. No entry of the model table gives the role `boiler` yet, and the
component table has no such role: a boiler module gets the role its type
number has at its place, or `other`, until a boiler module is seen in a real
module list or documented. `construction` is `monobloc`, `split` or `compact`. The product
name and the hardware type are always reported as the gateway sends them.
To find a table entry they are compared word by word: a name is split at
every character that is not a letter or a digit, and case and word order do not matter, but every word must be there,
the number of a size included. `Logatherm WLW MB-5 AR` is therefore the
documented `WLW-5 MB AR`, while `WLW MB-7 AR` is another size and `WLW MB
AR` alone matches nothing. A product line name such as `Logatherm` or
`Compress` may stand in front of a name only where the table allows it.
Role, family, construction, power and brand family come only from the model
table `heat_generator_models.json` and stay `null` without a matching entry;
nothing is derived from parts of a name or from the position of a module in
the list. The role comes from the hardware type. The
monobloc outdoor units WLW-5/7/10/12 MB AR, the outdoor units AW 4/5/7 OR-S
and AW 10/12 OR-T and the outdoor units of the CS3800i AW and CS8800i AW
also get the role `outdoor_unit` from their product name, because the
manufacturer documents name them as outdoor units; such a unit is recognised
even when it reports no hardware type. A module
that the model table gives no role, for example one without a hardware type,
gets the role that the [component table](system-components.md) gives its
type number at its place, only from an entry with the basis `rule`,
`observed`, `documented` or `expected` (for example `outdoor_unit` for type 65281 at
place 8); the type number and place are not part of what a restart keeps,
the plant model's stored row gives them back. Every table entry names its
evidence: `observed` (seen in the module list of a real installation) or
`documented` (stated in a datasheet or on a product page of the
manufacturer; the entry keeps the address, and only the manufacturer sites
listed in the table are accepted). The table holds:

- observed: Logatherm WLW176i-12 TP70 with the monobloc outdoor unit
  WLW-10 MB AR, as seen together in a real module list, and the hardware
  types `XCU_THH` (indoor unit) and `XCU_SRH` (outdoor unit), which the
  official local API documentation shows as well;
- documented: the indoor units WLW176i-12 E/TP70 and WLW186i-12 E/TP70 and
  the monobloc outdoor units WLW-5/7/10/12 MB AR with their power classes,
  the indoor units CS5800i AW 12 and CS6800i AW 12 (E, M, MB), the outdoor
  units AW 4/5/7 OR-S and AW 10/12 OR-T, and the outdoor units of the
  CS3800i AW and CS8800i AW.

Families are kept per product line (`wlw176i`, `wlw186i`, `wlw_mb_ar`,
`cs5800i_aw`, `cs6800i_aw`, `aw_or`, `cs3800i_aw`, `cs8800i_aw`); lines of
different brands are never equated. An outdoor unit that serves several
indoor lines has its own family, and the indoor unit names the line.
`construction` is set only where a manufacturer document names it; for the
WLW176i and WLW186i indoor units it comes from the system documentation,
which names the monobloc WLW MB AR as the only outdoor unit of these
systems, not from a statement about the indoor unit itself. The
power class belongs to the outdoor unit, not to the name of the indoor
unit, and is set only where a document states it for that unit (for
example 10 for WLW-10 MB AR and AW 10 OR-T); otherwise it stays `null`.
Other sizes and lines stay without meaning until an entry covers them; a
listed name in another spelling is the same name. A further model needs one table entry and a
test; the entity, its keys and the structure stay as they are. Modules
without a table entry for their product are listed in the diagnostics under
`heat_generator.unmapped_modules`; such a report lets the table grow.

Example: an installation with a Logatherm WLW176i-12 TP70 and a WLW-10 MB AR
reports:

```yaml
state: Logatherm WLW176i-12 TP70
heat_generators:
  - role: heat_source
    product_name: Logatherm WLW176i-12 TP70
    hardware_type: XCU_THH
    family: wlw176i
    construction: monobloc
    power_kw: null
  - role: outdoor_unit
    product_name: WLW-10 MB AR
    hardware_type: XCU_SRH
    family: wlw_mb_ar
    construction: monobloc
    power_kw: 10
primary:
  family: wlw176i
  construction: monobloc
  power_kw: null
  brand_family: bosch_group
  outdoor_power_kw: 10
outdoor_unit: WLW-10 MB AR
source: local
table_version: 1
known: true
```

With the cloud and the local access, a list that both agree on keeps the
source it was shown with, so an answer of the other access alone writes no
new state. When they disagree, the list shown last stays, and the diagnostics
report the disagreement (`heat_generator.conflict`). Every gateway follows
the same rules, iCom gateways included; a module whose hardware type has no
table entry and whose type number has no role gets the role `other`. The entity is created once a module with
a product name, evidence of the heat source type, a component at the heat
generator's place (place 8) or a known plant kind (`heat_pump`, `hybrid`,
`boiler`) is there; without any of them there is no entity and no log
message. Room controllers never get the entity; their module list names no
heat generator. A start from the stored inventory, which keeps no module
list, keeps the last state of an existing entity; the plant model's stored
row gives the new attributes at once, so a restart writes no new state.

#### Interface for cards (contract 1)

The sensor states the version of its interface in `contract_version` (now
`1`). Contract 1 keeps every key of the earlier sensor with the same values
and meaning and only adds keys. A sensor
without `contract_version` is an older version and has the keys of the table
above without the new ones. Every key of contract 1 is always present; lists
can be empty and values `null`. A sensor without a module with a product
name has `heat_generators: []`, `known: false`, `source: null`,
`outdoor_unit: null` and every value of `primary` `null`. The schema is
published as [`schemas/heat-generator-sensor.v1.json`](schemas/heat-generator-sensor.v1.json).

- New keys and new values (a new place, role, basis, plant kind or evidence
  code) can appear without a new version. Ignore keys and values you do not
  know.
- Within a version a key keeps its name, type and meaning. Removing or
  renaming a key, changing its type or changing what the state means raises
  the version; the old keys then stay for at least one stable release.
- Act only on component entries whose `basis` is `rule`, `observed`,
  `documented` or `expected`. An entry with the basis `name` is for display; its name
  never tells what a component does.
- The plant keys (`contract_version`, `plant_kind`, `plant_kind_evidence`,
  `fuel`, `cascade`, `heat_source_type`, `heat_pump_type`, `components`,
  `components_source` and `components_table_version`) are valid also while
  the state is `unknown`: a plant whose kind is known but that names no heat
  generator module and no component at the heat generator's place, for
  example a boiler, gets the sensor for these keys with the state `unknown`.
  Read the keys of the module list (`heat_generators`, `primary`,
  `outdoor_unit`, `source`, `known`, `state_basis`) only while the state is
  a real value. While the entity is `unavailable`, read nothing.

| Attribute | Content |
|---|---|
| `contract_version` | `1` |
| `state_basis` | `product_name` when the state is a module's product name; `component_type` when no module has a product name and the state is the name of the component at the heat generator's place (for example `CUHP`); `null` without either |
| `plant_kind` | `heat_pump`, `hybrid`, `boiler`, `ventilation`, `none` or `null` (see [plant kind](system-components.md#plant-kind)) |
| `plant_kind_evidence` | The evidence of `plant_kind` as fixed codes, for example `reported_heat_source_type` or `hybrid_manager_component` (list on the same page). The code `stored` (an input taken from the stored row after a restart) appears in the diagnostics only, so a restart does not change the sensor. |
| `fuel` | `gas`, `oil` or `unknown` for a boiler or a hybrid system, otherwise `null` |
| `cascade` | `true` for a heat pump cascade, `false` for a single heat pump system, `null` when the system type does not tell |
| `components` | One entry per component, sorted by place number, type number and product name (at most 32): `place` (place key, `null` for an unknown place), `place_number` (the place as reported), `type_number` (the type number as reported), `type_name` (the name in the component table, `null` without one), `role` (only from an entry with the basis `rule`, `observed`, `documented` or `expected`, otherwise `null`), `basis` and `product_name` (`null` without one). The gateway's own rows (place 72 or 75, type 17) and rows without a valid type (0) are left out. No versions, no serial numbers. This attribute is not recorded in the history. |
| `components_source` | `cloud` or `local`: which access supplied `components`; `null` without a list or without a valid component table |
| `components_table_version` | Version of the component table `system_components.json`; `null` when the table is missing or faulty (then `components` stays empty and the state is never a component name) |
| `heat_pump_type` | The heat pump type the heat sources report (`heatPumpType`): `air_water`, `exhaust_air_water` (an exhaust air heat pump), `brine_water` (a liquid source) or `water_water`; `null` without one or when two heat pumps report different types. `heat_source_type` stays as it is (`air` also for an exhaust air heat pump). Taken from the plant model's inputs, so a restart does not change it. Exhaust air heat pumps are tested with simulated data only |

A plant that names no heat generator module, for example an iCom heat pump,
gets the sensor as well. Its state is then the name of the component at the
heat generator's place; with several, one with a role comes first, then the
smallest type number. An iCom heat pump that reports its heat source as a
heat pump shows (shortened):

```yaml
state: CUHP
heat_generators: []
known: false
heat_source_type: null
contract_version: 1
state_basis: component_type
plant_kind: heat_pump
plant_kind_evidence: [reported_heat_source_type]
fuel: null
cascade: null
components:
  - place: heat_generator_control
    place_number: 8
    type_number: 172
    type_name: CUHP
    role: heat_source
    basis: observed
    product_name: null
  - place: system_controller
    place_number: 16
    type_number: 158
    type_name: MID
    role: system_controller
    basis: observed
    product_name: null
components_source: cloud
components_table_version: 3
heat_pump_type: null
```

Tested with a test case in the shape of the component list of a real iCom
heat pump; not yet confirmed on a real iCom heat pump.

On the installation of the example above, the new keys read
`contract_version: 1`, `state_basis: product_name`, `plant_kind: heat_pump`
with the evidence `reported_heat_pump_type`, `reported_heat_source_type` and
`reported_system_type`, `cascade: false`, and three components: the indoor
unit and the outdoor unit at place 8 and the system controller at place 16.

### Firmware update

Each cloud gateway gets an update entity **Firmware**, read-only. It shows the
installed gateway firmware and, when the cloud offers an update, its version
and a link to the release notes (`release_url`, in the language of Home
Assistant, else English, else the first link). The integration never fetches
the release notes and never installs: the entity has no install function.
Installing normally stays in the Bosch or Buderus app: an update interrupts
the gateway and the heating system for a while, can change what the local
access offers, and an install action in Home Assistant could be started by an
automation. Two separate controls, both disabled by default (*Configuration*),
do what the app's menu does, only when you use them (expected, untested on a
real device):

- **Start gateway update** (button) starts the offered update with one
  request. It is available only while an update is offered (`waiting` or
  `denied`); a refusal is reported and nothing is repeated. After a press it
  stays unavailable for that version until the next regular read of the list.
  Home Assistant never starts an update by itself.
- **Automatic gateway updates** (switch) switches the gateway's automatic
  updates through the cloud's firmware update service, never through
  `/gateway/update/enabled`. It exists only where the list reports the
  setting as changeable. Switching sends one request and reads the list again
  (after 2, 4 and 8 seconds) until it shows the new setting; otherwise it
  reports that the change was not confirmed. The attributes are `auto_update_enabled` and
`auto_update_changeable` (the gateway's own automatic update) and
`update_state`, the state the cloud reports for the update (`waiting`,
`denied`, `approved`, `none`, `unknown`, or another reported value as it
is). `waiting` and `denied` count as an offered update and `approved` as an
update being installed, each only with a version other than the installed
one (expected, untested). `none`, `unknown` and any other state keep the
entity current and are only shown in `update_state`. Without a version in the
list, the entity shows the firmware version the gateway reports.

The list is not a resource path. It is read once about ten minutes after the
start (spread over three minutes per gateway), then every six hours, without
a retry of its own; the pause after a rate limit applies as for every request,
and a round while the cloud is paused or unreachable sends nothing and looks
again after an hour. A gateway the list refuses (HTTP 403, 404 or 405) or does
not name gets no entity, or an existing one becomes unavailable; it is then
read once a day. An answer of an unexpected shape also makes the entity
unavailable. The last answer is shown for 13 hours after it was read. After a
restart of Home Assistant, the entity shows the answer it kept from before
until the first new read, again only within these 13 hours; an older or
missing answer leaves it unavailable until then. The function is tested with
simulated answers only and is expected, untested on a real device.

Some K40 gateways serve the status paths above without listing them in the
PointT reference tree. The integration probes only this bounded, documented
set during discovery. Unsupported paths are ignored and are not added to
recurring polling. Known array and multipart entities are defined from their
stable schema, so an empty startup value does not make an entity disappear for
the entire Home Assistant session.

## Heating circuits

The confirmed installation creates 14 core entities. Optional capabilities add
entities only when the gateway returns them. An empty optional name produces
no entity; a configured name is added dynamically.

| Entity | HA type | PointT resource | PointT reports writable | Controllable in HA | Polling |
|---|---|---|:---:|:---:|---:|
| Active schedule | Sensor; select with at least two values (a program A or B that cannot be read is left out, the current one stays) | `/heatingCircuits/{hc}/activeSwitchProgram` | Yes | Yes, A/B and every further value the gateway lists, such as `hp_optimized` ("No time program", expected, untested) | 5 min; read back after change |
| Time program B release | Select (configuration, disabled) | `/heatingCircuits/{hc}/switchPrograms/enableB` | Yes | Yes, the advertised values (expected, untested); the active schedule is read again afterwards | 5 min; read back after change |
| Control type | Sensor and select (disabled), not on room controllers | `/heatingCircuits/{hc}/controlType` | Yes | Yes, the advertised values except `ISRC` (expected, untested); see [heating controls](heating-controls.md#heating-curve-room-influence-and-control-type-of-a-circuit) | 5 min; read back after change |
| Target temperature | Sensor | `/heatingCircuits/{hc}/currentRoomSetpoint` | No | No | 60 s |
| Current heating/cooling status | Sensor | `/heatingCircuits/{hc}/currentSuWiMode` | No | No | 60 s |
| Heating/cooling mode | Sensor | `/heatingCircuits/{hc}/heatCoolMode` | No | No | 60 s |
| Heating system | Diagnostic sensor | `/heatingCircuits/{hc}/heatingType` | No | No | startup only |
| Dew point (calculated) | Derived temperature sensor | `roomtemperature` + `actualHumidity` | No | No | with both 60 s inputs |
| Manual setpoint | Sensor and number control | `/heatingCircuits/{hc}/manualRoomSetpoint` | Yes | Yes | 5 min; read back after change |
| Maximum supply temperature | Sensor (disabled) and number control (disabled) | `/heatingCircuits/{hc}/maxFlowTemp` | Yes | Yes; whole degrees (Celsius) | 5 min; staggered read-back after change |
| Target supply temperature (only where the circuit reports it in °C; not every gateway firmware reports it) | Diagnostic sensor, °C | `/heatingCircuits/{hc}/targetSupplyTemp` | No | No | 60 s, with the heating supply setpoint; 5 min where the cloud reports both as writable |
| Heating supply setpoint (as above; expected, untested on a real installation) | Diagnostic sensor, °C | `/heatingCircuits/{hc}/heatingFlowSetpoint` | No | No | 60 s; 5 min where the cloud reports it as writable |
| Name (only when configured) | Diagnostic sensor | `/heatingCircuits/{hc}/name` | Yes | No | 5 min (15 min while all its entities are disabled); startup only when reported read-only |
| Circuit name | Text control (disabled) | `/heatingCircuits/{hc}/name` | Only on K30/K40 with a known `valueConfig` coding | Yes (expected, untested) | 5 min (15 min while all its entities are disabled); read back after change |
| Operation mode | Sensor and select | `/heatingCircuits/{hc}/operationMode` | Yes | Yes | 5 min; staggered read-back after change |
| Operating status | Sensor | `/heatingCircuits/{hc}/overallStatus` | No | No | 60 s |
| Schedule type | Sensor | `/heatingCircuits/{hc}/switchProgramMode` | Yes | In the schedule dialog after a confirmation (expected, untested) | 5 min |
| Schedule name A | Sensor | `/heatingCircuits/{hc}/switchPrograms/nameA` | Yes | No | 5 min |
| Time program A (B) | Diagnostic enum sensor; a program with temperatures (`absolute`) is a temperature sensor | `/heatingCircuits/{hc}/switchPrograms/A` | Yes; enabled when the gateway reports it writable (first registration only) | Yes, under Configure and with the action `set_switch_points` | 15/30 min; scheduled level recalculated locally each minute; read back after change |
| Time program name A (B) | Text control (enabled by default) | `/heatingCircuits/{hc}/switchPrograms/nameA` | Only with a known `valueConfig` coding, not on iCom | Yes (expected, untested) | 5 min; read back after change |
| Cooling time program | Diagnostic enum sensor (`on`/`off`) | `/heatingCircuits/{hc}/cooling/switchPrograms/A` | Yes when writable | Yes, when limits and the cooling level `on` are reported (expected, untested) | 15/30 min |
| Heating temperature | Sensor and number control | `/heatingCircuits/{hc}/temperatureLevels/comfort2` | Yes | Yes | 5 min; read back after change |
| Setback temperature | Sensor and number control | `/heatingCircuits/{hc}/temperatureLevels/eco` | Yes | Yes | 5 min; read back after change |
| Summer/winter switching | Sensor (disabled) and select | `/heatingCircuits/{hc}/suWiSwitchMode` | Yes | Yes, not on room controllers (expected, untested) | 5 min; read back after change |
| Heating limit outdoor temperature | Sensor (disabled) and number control | `/heatingCircuits/{hc}/suWiThreshold` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Cooling: room setpoint | Sensor and number control (enabled by default) | `/heatingCircuits/{hc}/cooling/roomTempSetpoint` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Cooling: outdoor temperature limit | Sensor (disabled) and number control (enabled by default), only while cooling is offered | `/heatingCircuits/{hc}/cooling/outdoorThreshold` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Away temperature | Sensor (disabled) and number control | `/heatingCircuits/{hc}/awayTemperature` or `.../temperatureLevels/awayTemperature` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Cooling temperature | Sensor (disabled) and number control (enabled by default) | `/heatingCircuits/{hc}/cooling/temperatureLevels/on` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Boost | Sensor (disabled) and switch (enabled by default; also the preset *Boost* of the thermostat), only with exactly the values `on` and `off` advertised, not on room controllers | `/heatingCircuits/{hc}/boostMode` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Boost duration | Sensor (disabled) and number control (enabled by default), only with limits | `/heatingCircuits/{hc}/boostDuration` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Boost temperature | Sensor (disabled) and number control (enabled by default), only with limits | `/heatingCircuits/{hc}/boostTemperature` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Cooling: operation mode | Sensor and select (enabled by default), only with the advertised modes `off`, `manual`, `auto` | `/heatingCircuits/{hc}/cooling/operationMode` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Cooling: control type | Sensor (disabled) | `/heatingCircuits/{hc}/cooling/controlType` | Yes | No | 5 min |
| Setpoint optimization | Sensor (disabled) and switch (enabled by default), not on room controllers | `/heatingCircuits/{hc}/setpointOptimization` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Open window detection | Switch (disabled), only when the path is found, not on room controllers | `/heatingCircuits/{hc}/openWindowDetection/enabled` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Cooling start outdoor temperature (circuit) | Number control (disabled), only when the path is found | `/heatingCircuits/{hc}/suWiCoolingThreshold` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Heating curve base point | Sensor (disabled) and number control, only when writable with limits, not on room controllers | `/heatingCircuits/{hc}/heatCurveMin` | Yes (iCom) | Yes, never above the end point (expected, untested) | 5 min; read back after change |
| Heating curve end point | Sensor (disabled) and number control, only when writable with limits, not on room controllers | `/heatingCircuits/{hc}/heatCurveMax` | Yes (iCom) | Yes, never below the base point (expected, untested) | 5 min; read back after change |
| Room influence | Sensor (disabled) and number control (K), only when writable with limits, not on room controllers; 0 means no room influence and shows unknown with `reported_state: off` (in the controls dialog "Off"); 0 can be set only where the gateway reports the minimum 0 | `/heatingCircuits/{hc}/roomInfluence` | Yes (iCom) | Yes (expected, untested) | 5 min; read back after change |

The select is created only when the heating circuit currently reports the
`stringValue` type, writeability, and all three allowed raw values `off`,
`manual`, and `auto`. A change is sent exactly once by PUT and succeeds only
after a separate GET returns the same value. Because the physical K40 system
reported rapid consecutive changes with a delay, the integration performs up
to three staggered read-back checks. It never repeats the PUT. The sequence
**Manual → Auto → Manual** was confirmed.

The read-only schedule-type sensor recognizes all three known modes: `level`
is shown as **Temperature level**, `levels` as
**Temperature Levels**, and `absolute` as **Freely Adjustable Temperatures**.
The latter means that each schedule period can use an independently chosen
temperature. The switch points of a program are changed under **Configure**
(time programs) or with the action `set_switch_points` on its time-program
sensor; see [heating controls](heating-controls.md). Changing hot water
program A was confirmed on a real installation; the other programs are
expected, untested.

The time-program sensors show the level scheduled by program A (or B) for the
current local time. A sensor is enabled when the gateway
reports its program writable at its first registration, so the dialog and the
action have a target; a read-only program's sensor is disabled by default, and
an existing entry keeps its enablement. Their attributes list
the switch points per weekday as local wall-clock times (`HH:MM level`), the
total and per-day limits and the time raster reported by the device. These
calculated values do not confirm which program is selected or whether manual
operation, a holiday or another override is active. Use the separate operating
status and current-setpoint entities for the controller's reported state.

The calculation uses the gateway's time zone when it can be resolved, otherwise
Home Assistant's configured zone. It runs locally each minute, writes state
only when the level changes and makes no cloud request. At a clock change it
reevaluates the schedule for the new local time, including a skipped or repeated
hour. This calculation is covered by software tests; the controller's behavior
during clock changes has not been physically confirmed.

A program with an unexpected shape, no switch points or an unknown setpoint
reference creates no sensor. An existing sensor becomes unknown until a valid
program is read again, while its identity, custom name and activation settings
are preserved, including across a restart. New valid level keys update the enum
options during normal polling; keys without a translation are displayed as
reported. On the reference WLW186i, heating allowed two and hot water six switch
points per day in a 15-minute raster.

Other enum-like diagnostic values are normalized from their exact PointT
spellings. This includes heating and
cooling control types, hot water following the heating schedule, heat-pump and
heat-source variants, system layouts, energy-management activity, and the PV
contact state. Unknown future values remain safely unavailable until their
meaning is known.

The calculated dew point is created only when the same heating circuit exposes
both `/heatingCircuits/{hc}/roomtemperature` in °C and
`/heatingCircuits/{hc}/actualHumidity` in percent. It uses the Magnus formula
with `a = 17.62` and `b = 243.12 °C`, causes no additional cloud requests,
and becomes unavailable when either source is unavailable. Its attributes show
the two source measurements and formula constants. It is not the controller's
cooling-flow setpoint and does not apply an unknown installer safety offset.

## Domestic hot water

These 16 core entities are created for every available domestic-hot-water
circuit. Optional fresh-water-station and service values are added only when
reported.

A circuit often reports exactly 0 as the actual hot-water temperature
although it flags the value available: an instantaneous water heater without
a tank (`hotWaterSystem` `instant`) and, as reported for a storage system
behind a room controller, a tank whose sensor is not connected. A tank is
never at 0 °C, so that 0 is the missing sensor: the sensor and the water
heater show the temperature as unknown, whatever the hot-water system says. A
real reading above 0 is shown as it is.

The extra hot-water duration of a KM200 with an RC300 has been reported with
the unit `mins` and limits such as 225 to 960, which looks like units of a
fifteenth of a minute (15 minutes = 225, one hour = 900). The scale is
unclear and I do not convert anything. When the lower limit is 120 or more in
`mins`, the number control is created disabled, so nothing is written by
accident; the sensor shows the value as reported. I am looking for someone
with such a device who can check what a written value does.

The extra hot-water duration uses full hours where the system's
shortest duration is 60 minutes or more (the K40: 60 to 2,880 minutes) and on
systems with an HMI800 HP Light (component type 240 in `/system/info`): the
control runs from the first to the last full hour within the reported limits
in steps of 60 minutes, and another value is refused before anything is sent,
also in **Operate appliance**. Other systems keep 15-minute steps. A reading
off the full hours stays shown as it is.

On a combination boiler (the kind the water heater shows: `dhwType` `COMBI`
in any letter case) that reports a writable
extra hot-water duration which takes 60 minutes now, switching extra hot water
on first sets 60 minutes and then starts it, each written once and read back
(expected, untested). If the duration is refused or not confirmed, nothing is
started: I prefer that to a start with an unknown duration. Otherwise the
start alone is written and the boiler's own duration applies.

After a hot-water temperature above 60 °C has been confirmed, Home Assistant
shows a persistent notice about the risk of scalding; the value is saved as
set (see [PointT hot water](pointt-hot-water.md)).

| Entity | HA type | PointT resource | PointT reports writable | Controllable in HA | Polling |
|---|---|---|:---:|:---:|---:|
| Hot water temperature | Sensor | `/dhwCircuits/{dhw}/actualTemp` | No | No | 60 s |
| Extra hot water | Sensor and switch | `/dhwCircuits/{dhw}/charge` | Yes | Yes | 5 min; read back after change |
| Extra hot water duration | Sensor and number control | `/dhwCircuits/{dhw}/chargeDuration` | Yes | Yes; steps of 15 minutes, full hours from a 60-minute minimum or with an HMI800 HP Light | 5 min; read back after change |
| Extra hot water remaining time | Sensor | `/dhwCircuits/{dhw}/chargeRemainingTime` | No | No | 60 s |
| Current setpoint | Sensor; temperature shown by the water heater | `/dhwCircuits/{dhw}/currentSetpoint` | No (on every known gateway) | Only where reported writable: through the water heater and a reset button, disabled by default (expected, untested) | 60 s |
| Current temperature level | Sensor | `/dhwCircuits/{dhw}/currentTemperatureLevel` | No | No | 60 s |
| Name | Diagnostic sensor | `/dhwCircuits/{dhw}/name` | Yes | No | 5 min (15 min while all its entities are disabled); startup only when reported read-only |
| Circuit name | Text control (disabled) | `/dhwCircuits/{dhw}/name` | Only on K30/K40 with a known `valueConfig` coding | Yes (expected, untested) | 5 min (15 min while all its entities are disabled); read back after change |
| Active schedule | Sensor (disabled) and select (enabled by default) | `/dhwCircuits/{dhw}/activeSwitchProgram` | Where reported (iCom: asked once per circuit) | Yes, A/B (expected, untested) | 5 min; read back after change |
| Operation mode | Sensor and select | `/dhwCircuits/{dhw}/operationMode` | Yes | Yes | 5 min; read back after change |
| Operating status | Sensor | `/dhwCircuits/{dhw}/overallStatus` | No | No | 60 s |
| Temperature reduction during fault | Sensor and switch | `/dhwCircuits/{dhw}/reduceTempOnAlarm` | Yes | Yes | 5 min; read back after change |
| Extra hot water setpoint | Sensor and number control | `/dhwCircuits/{dhw}/singleChargeSetpoint` | Yes | Yes | 5 min; read back after change |
| Thermal disinfection | Sensor | `/dhwCircuits/{dhw}/tdMode` | No | No | 60 s |
| Thermal disinfection mode (only where the gateway reports the mode writable with at least two values, the current one among them; disabled; a confirmed switch-off shows the Legionella notice, switching on removes it) | Select | `/dhwCircuits/{dhw}/tdMode` | Yes | Yes | 60 s |
| Start threshold Eco+ | Sensor and number control | `/dhwCircuits/{dhw}/temperatureLevels/eco` | Yes | Yes | 5 min; read back after change |
| Start threshold Comfort | Sensor and number control | `/dhwCircuits/{dhw}/temperatureLevels/high` | Yes | Yes | 5 min; read back after change |
| Start threshold Eco | Sensor and number control | `/dhwCircuits/{dhw}/temperatureLevels/low` | Yes | Yes | 5 min; read back after change |
| Setpoint level off | Sensor | `/dhwCircuits/{dhw}/temperatureLevels/off` | No | No | 15 min |
| Time program A | Diagnostic enum sensor | `/dhwCircuits/{dhw}/switchPrograms/A` | Yes; enabled when the gateway reports it writable (first registration only) | Yes, under Configure and with the action `set_switch_points` | 15/30 min; scheduled level recalculated locally each minute; read back after change |
| Hot water time program (WDDW2) | Diagnostic temperature sensor (`off` → no value, attribute `scheduled: off`) | `/dhwCircuits/dhw1/switchPrograms/program1` | Yes when writable | Yes, with limits and the `manualSetpoint` range (expected, untested) | 15/30 min |
| Heating / cooling time program (zone) | Diagnostic temperature sensors | `/zones/{zone}/switchPrograms/heating`, `.../cooling` | Yes when writable | Yes, with limits, range and step (expected, untested) | 15/30 min |
| Ventilation time program | Diagnostic enum sensor | `/ventilation/zone1/switchPrograms/cp` | Yes when writable | Yes, with the levels listed in `ventilationLevels` (expected, untested) | 15/30 min |
| Thermal disinfection start time (K30/K40 in the cloud; disabled; a time of day such as 03:30 with the minutes in the attribute `minutes_after_midnight`, no unit and no statistics; in another unit than minutes it shows unknown) | Diagnostic sensor | `/dhwCircuits/{dhw}/tddayTime` | No assumption | No (shown only) | 1 h |
| Thermal disinfection day (K30/K40 in the cloud; disabled; a weekday or every day) | Diagnostic sensor, state | `/dhwCircuits/{dhw}/tdweekDay` | No assumption | No (shown only) | 1 h |
| Ventilation level: moisture protection, reduced, nominal, intensive, demand, off (K30/K40 in the cloud; disabled; the air flow of each level in the unit reported, usually %, on some units m³/h; no statistics) | Diagnostic sensors | `/ventilation/{zone}/ventilationLevels/{min,red,nom,max,dem,off}` | No assumption | A number for each level reported writable with both limits (disabled, see [ventilation](heating-controls.md#ventilation-operating-mode-and-filter-time)) | 1 h |

Number controls use the minimum and maximum reported by the gateway. They are
created only when both limits are complete and lie within a broad plausibility
range: −30 to 100 °C (converted for °F and K) for temperatures and 0 to 2,880
minutes for durations. The range only rejects corrupt metadata, such as a
placeholder maximum of 6,553.5 °C; it prescribes no reference-device limits.
Heating-circuit setpoints use the 0.5 °C step
confirmed on a real installation. PointT reports no step for hot-water
temperatures; a physical test with 0.5 °C was not confirmed initially and later
appeared rounded to the next whole degree. All hot-water temperature controls
therefore use a 1 °C step (the hot-water temperature of a room controller
that reports no step uses 0.5 °C, see [room controllers](room-controllers.md)).
Because the gateway rounds these Celsius setpoints,
a value off this grid (for example 52.5 °C for hot water or 20.3 °C for a
heating circuit) is rejected before anything is sent; this holds for every
spelling of degrees Celsius the gateway may report (`C`, `°C`, `Celsius`
…). A thermostat or water heater command in °F is set to the nearest grid
value; a value within the limits stays within them, so
where a reported maximum or minimum is not on the grid itself, the last grid
value within that limit is written instead of refusing the command. The
temperature numbers follow the same rule. Other controls keep accepting every value
within the gateway's limits.

The maximum-supply-temperature control adopts the minimum and maximum reported
by each individual gateway instead of assuming the 30–60 °C range observed on
a real installation. The broad plausibility range above only rejects
obviously corrupt metadata. The control uses whole-degree steps and is disabled
by default because it is an installer-level limit rather than an everyday
setpoint.

The K40 also referenced stop temperatures (`highStop`, `lowStop`,
`ecoStop`) and charging deltas (`highChargingDelta`,
`lowChargingDelta`, `ecoChargingDelta`), but PointT returned HTTP 403 for
them. They cannot be exposed as Home Assistant entities even though they are
visible in the local expert menu.

The PointT levels and the app's names belong together as follows: `eco` is
Eco+, `low` is Eco and `high` is Comfort, in the mode select, the hot water
entity and the three start thresholds. A start threshold is the hot water
temperature below which the heat pump starts a charge in that level; the
controller calls it the start temperature, and its stop temperature is not
available. They are named *Start threshold Eco+*, *Start threshold Eco* and
*Start threshold Comfort*; the sensor of the `off` level is *Setpoint level
off*, the
value set for that level (0 °C on a WLW176i heat pump). On that heat pump the Eco+ start
temperature is the lowest (40 °C), Eco and Comfort follow (51 °C and
53 °C). Home Assistant drops the "+" when it builds an entity ID, so the
Eco+ and the Eco start temperature get the same base ID: one ends in
`…_eco_start_temperature`, the other in `…_eco_start_temperature_2`. On that
installation the first one is Eco+ and the second one Eco. The names always
show the right level; if in doubt, the unique ID ends in
`temperatureLevels:eco` (Eco+) or `temperatureLevels:low` (Eco).

The hot water entity has a temperature control that changes the
level active now (Comfort, Eco or Eco+ by the mode, the level of the current
schedule point, Comfort on a combination boiler) and offers none while hot
water is off; the temperature it shows stays the reported current setpoint
(see [PointT hot water](pointt-hot-water.md#temperature-control)).

## Heat sources

The core counters and information are created for every available heat source.
Optional values are omitted when the corresponding PointT path is unavailable
or its live schema does not match the documented type and unit.

| Entity | HA type | PointT resource / subvalue | PointT reports writable | Controllable in HA | Polling |
|---|---|---|:---:|:---:|---:|
| Heat pump type | Diagnostic sensor; states `air_water`, `brine_water` (a liquid source), `exhaust_air_water` and `water_water`, the names of the attribute `heat_pump_type` of the heat generator sensor | `/heatSources/{hs}/heatPumpType` | No | No | startup only |
| Current power | Sensor | `/heatSources/{hs}/actualPower` | No | No | 60 s |
| Current power percentage | Sensor | `/heatSources/{hs}/powerPercentage` | No | No | 60 s |
| Defrost active | Binary sensor or status sensor | `/heatSources/{hs}/defrostActive` | No | No | 60 s |
| Brine inlet temperature | Sensor | `/heatSources/{hs}/brineCircuit/collectorInflowTemp` | No | No | 60 s |
| Brine outlet temperature | Sensor | `/heatSources/{hs}/brineCircuit/collectorOutflowTemp` | No | No | 60 s |
| Number of starts Total | Diagnostic sensor | `/heatSources/{hs}/numberOfStarts` → `total` | No | No | 15 min |
| Number of starts Heating | Diagnostic sensor | `/heatSources/{hs}/numberOfStarts` → `ch` | No | No | 15 min |
| Number of starts Cooling | Diagnostic sensor | `/heatSources/{hs}/numberOfStarts` → `cooling` | No | No | 15 min |
| Number of starts Hot water | Diagnostic sensor | `/heatSources/{hs}/numberOfStarts` → `dhw` | No | No | 15 min |
| Number of starts Pool heating | Diagnostic sensor | `/heatSources/{hs}/numberOfStarts` → `pool` | No | No | 15 min |
| Condenser outlet temperature (TC3) | Diagnostic sensor | `/heatSources/{hs}/supplyFlowCondenserTemp` | No | No | 60 s |
| Compressor speed (K30/K40 in the cloud; disabled; in the unit reported, % or Hz; with a local access the existing local entity stays, as for TC1) | Diagnostic sensor | `/heatSources/{hs}/refrigerant/compressorActualSpeed` | No | No | 60 s |
| Refrigerant circuit status (K30/K40 in the cloud; disabled; states such as heating, defrosting or hot water; with a local access the existing local entity stays, as for TC1) | Diagnostic sensor, state | `/heatSources/{hs}/refrigerant/status` | No | No | 60 s |
| Heat source type | Diagnostic sensor; also `/heatSources/type` of a room controller, whose `Hybrid_Gas`, `Hybrid_Oil` and `No_Applicance` show as `hybrid_gas`, `hybrid_oil` and `no_appliance` | `/heatSources/{hs}/type` | No | No | startup only |
| Operating time Total | Diagnostic sensor | `/heatSources/{hs}/workingTime` → `total` | No | No | 15 min |
| Operating time Heating | Diagnostic sensor | `/heatSources/{hs}/workingTime` → `ch` | No | No | 15 min |
| Operating time Cooling | Diagnostic sensor | `/heatSources/{hs}/workingTime` → `cooling` | No | No | 15 min |
| Operating time Hot water | Diagnostic sensor | `/heatSources/{hs}/workingTime` → `dhw` | No | No | 15 min |
| Heat source info (entries) (disabled) | Diagnostic sensor; only the number of entries of the list, no content and no attributes; a heat source other than the first adds its number | `/heatSources/{hs}/info` | No | No | 15 min; 30 min with cloud-friendly profile |
| Heat source delay timers (entries) (disabled) | Diagnostic sensor; only the number of entries of the list, no content and no attributes | `/heatSources/delayTimer` | No | No | 15 min; 30 min with cloud-friendly profile |

Start-counter entities are registered even when the discovered resource has an
empty or partial startup payload. Pool-heating starts are always created, but
disabled by default, because not every system heats a pool; enable them if
yours does. Other parts missing from the reading they are first
created from, such as cooling starts on a gas boiler, are created disabled
as well; existing entities keep their setting. They are named **Anzahl der Starts Poolheizung** in German and **Number of
starts Pool heating** in English. Find them under **Settings → Devices &
services → Entities**, filtered by this integration. The value stays unknown
until the gateway supplies `pool`. It uses the existing 15-minute request,
with no additional polling.

The total starts and the heat source total operating time of all heat sources
(`/heatSources/numberOfStarts`, `/heatSources/workingTime/totalSystem`) are
created disabled when the system reports exactly one heat source:
they then show the same values as its total starts and total operating time.
On a heat pump the total operating time is the run time of the compressor
(the app: "Compressor operating hours total").
With a cascade or a hybrid system they stay enabled. Existing entities keep
their setting.

The brine names follow the apps: `collectorInflowTemp` is the brine coming
back from the ground collector into the heat pump (brine inlet, the warmer
one while the heat pump heats), while `collectorOutflowTemp` is the brine
leaving the heat pump for the collector (brine outlet). Per-source paths are
probed only for IDs actually reported below `/heatSources`.

What the entries of `/heatSources/{hs}/info` and `/heatSources/delayTimer`
mean is not known yet. Their sensors therefore show only how many entries the
list has; the [diagnostics](diagnostics.md) add the field names of the
entries and how many entries of each kind there are, never a value. Neither
list becomes a generic entity.

## Readings only the local access provides

Every reading the local access offers becomes an entity. Readings that are not
needed in everyday operation are only disabled by default, never left out:
other systems may report values where the confirmed installation shows none.
Identifiers, addresses, network and privacy data are never entities, nor are
structures without a single value that feed other features (for example the
zone configuration or the device lists).

Controller signals (`/signals/…`) take the gateway about ten times as long to
answer as other readings. Most are read every minute: every state that can
show a short event (compressor, defrost, valves, heaters, pumps and relays,
hot water runs, blocks, alarms, the smart grid mode, cooling active) and every
measurement. Signals that cannot show a short event are read less often, for
every heating circuit, hot water circuit and heat pump alike: clocks without a
meaning of their own and fixed wiring (`SRC.RelativeTime`,
`SC.RTC.RelativeTimer`, `SRC.CUHP.PC0ConnectedToLIN` to
`PC2ConnectedToLIN`, `GWEEBUS.CommissioningStatus`) every hour; the holiday
states (`SC.HolidayNew.1.State` to `8`, `SC.HC1.HolidayMode`,
`SC.DHW1.HolidayModeNew`, `SC.DHW1.HolidayAutoTD`), setpoints and limits
(`SC.HC1.FlowTempSetp`, `SC.HC1.MaxFlowTempSetp`,
`SC.HC1.RTSD.CurrentRoomTempSetp`, `SRC.HC1.FlowCtrl.ReqFlowTemp`, the
energy management supply setpoints, the minimum cooling supply setpoint),
the damped outdoor temperature, the run-time and start counters
(`SRC.CUHP.Stats.ControlUnit`, `SRC.CUHP.HP1.Stats.…`), the season and
silent mode, `SC.HC1.FPD.Active`, `SC.HC1.RTSD.PreventionEcoModeActive`,
the EEBus status and the
compressor start temperature every 5 minutes. A longer interval set for the
local access applies to them as well, and a signal whose entities are all
disabled is read hourly, except counters, run times and faults. A counter
misses nothing; its history only gets
fewer points. After a setpoint changes, *Supply above setpoint (calculated)*
can use the previous setpoint for up to 5 minutes.

With a local access, some readings exist only locally on many systems: the
cloud does not offer them, but the local access reads them anyway with its
polling plan, so they cause no additional requests. They become their own
sensors, but only for paths the local access of this system could actually
read and only when the cloud offers no resource for the same path. They stay
unavailable without a current local reading; there is no cloud value to fall
back to. Meanwhile they keep the unit and device class of their last reading
(after a restart those stored with their entity), so stopping Home Assistant
or a pause of the local access does not change their entity registry entries
or display precision. After a start, a local sensor becomes available when its
reading has been read once; the local access reads one resource after the
other and, after a timeout, waits a minute before it reads on, so this can take
a few minutes. A device state such as an open sensor or too little flow is shown as
unknown, never as a number. A reading the local access reports as a number is
offered for that reason, also while it reports an error marker; its value is
then unknown. The same rules apply with and without the cloud. The setting **Use local values for existing
entities** does not affect them. If the cloud offers the same path later (for
example after a new discovery, or when the children of a refused directory are
read directly), a sensor with a reviewed name and states (for example the
compressor speed or the refrigerant circuit status) stays as it is: its unique
ID, entity ID, name, states, statistics and settings do not change and no
cloud sensor is added for that path. The cloud's value becomes its second
source: for a reading both accesses report identically, the setting **Use local
values for existing entities** decides as for every such reading (with it off
the cloud value is shown, the local one while there is no current cloud value);
any other reading shows its local value first and the cloud's only while there
is none. The attribute `source` names the access shown. While a local access
is set up, a reviewed reading ends up with its local-only entity, whichever was
set up first: a reading new to the entry gets it while the local access is
switched on. A cloud entity such a reading already has is never removed while
it is in use (enabled, switched off by you, or with your name, icon, area or
labels). At the next start it continues as the local-only entity with its
entity ID (also one you changed), settings and statistics, so automations,
scripts and dashboards keep working; its name, category and states become the
reviewed ones, and a repair notice names it. This needs the same native unit,
the same state class if it had one, and a local-only entity that can be added
now (a current local reading, or a reading with a fixed form); otherwise the
cloud entity stays as it is. A cloud entity the integration created disabled
is removed instead, and the local-only entity is added. If an earlier version
removed a local-only entity, it returns with its entity ID and settings,
unless a cloud entity of the same reading is in use (that one continues, as
above). One an earlier version handed over to the cloud's sensor keeps its
entity ID and settings and gets its reviewed name and states again (with the
same native unit and state class; otherwise it stays the cloud's). Next to a
registered local-only entity, a cloud entity of the same reading that is in
use is not removed either: it is no longer provided, and a repair notice names
it together with the entity that shows the reading now. For other local-only
sensors the cloud entity takes over. When the cloud's
sensors are set up (at a start, a reload or when a system joins its cloud),
before any of them is added, the local-only entity continues as the cloud's
sensor, with its entity ID, name, area, recorded states and statistics, if
exactly one cloud sensor exists for that path, it is not registered yet, the
native unit of the last local reading equals the cloud's (a display unit chosen
in Home Assistant does not matter), the state class stays the same or the
local-only entity had none, and the local-only entity was not disabled by the
integration. A local-only entity that never showed a reading is not continued.
Otherwise, and for a path the cloud starts offering while Home Assistant runs
(the same rules apply there), a local-only entity the integration disabled and
nobody changed is removed as before. One in use (enabled, disabled or hidden by
you, renamed or otherwise customised, or used by an automation or a script)
stays and keeps showing the reading, now from the cloud. Only when its unit or
state class does not fit the cloud's sensor, that sensor is added at once under
its own entity ID, and the old entity stays unavailable until you remove it in
the repair notice (second list). For this comparison a local-only sensor keeps
the native unit of its last reading in its entity settings; the entry drops it
when the cloud's sensor continues it.

<a id="entities-without-a-source"></a>
After the local access is removed, the local-only entities stay registered;
those no other access of the system delivers are unavailable. They are never
removed automatically, and neither are the installation date and the six load
sensors of the local access. Entities the integration disabled, nobody changed
and no configured access of the system could deliver any more (switched off or
not) are listed in the repair notice **Entities without a source can be
removed** once two checks at least 24 hours apart found them (at a start and
once a day, only while the system runs normally); they are removed only when
you confirm it there. Enabled entities without a source that nobody customised
(no name, icon, area or label) and no automation, script, scene or group uses
are listed there too, in a third list where nothing is ticked: Home Assistant
cannot tell whether a dashboard, a template or a helper uses them, so tick one
only if none of these uses it. Entities you changed (renamed, given an icon,
an area or a label, disabled or hidden), entities a device disabled, and
entities that an automation, a script, a scene or a group uses are not listed; you can disable or hide
them, and with the local access they show values again. Home Assistant keeps a
removed entry while the
integration's entry exists (and 30 days after that entry is removed): when the
access is added again, the entity comes back with its entity ID and settings.
They belong to the system's cloud
access: while that access is stopped (for example waiting for a new sign-in),
they are not provided either, except while the system's entities come from the
stored inventory or from its local readings alone (see
[when the cloud stops](source-selection.md#when-the-cloud-stops)).

| Enabled | Readings |
| --- | --- |
| yes | current supply setpoint, primary flow rate (L/h), compressor and electric heater power (W), refrigerant circuit status, heating circuit pump, thermal disinfection running, silent mode, utility power block, outdoor unit fan (PL3) and primary heating pump (PC0) speed (%), primary supply temperature (TC1), air intake temperature (TL2), hot gas (TR6), liquid line heating (TR3), high-pressure (JR1), low-pressure (JR0) and suction line (TR5) temperatures |
| no | cylinder temperature (the same value as the hot water temperature), liquid line cooling (TR4) and compressor temperatures; compressor speed (%, practically the same value as the enabled compressor modulation); a second compressor power reading and a coarse electric heater power; ventilation readings: exhaust, extract, outdoor and supply air temperatures, indoor, outdoor and highest humidity (%), indoor, outdoor and highest air quality (ppm, no device class), exhaust and supply fan power, summer bypass flap and auxiliary heater power (%), exhaust fan speed (rpm), supply fan speed (no device class or statistics), run time (min, with long-term statistics) and filter remaining time (min, no statistics) and the exhaust fan level; which parts a power limitation affects (`/system/powerConstraints/affectedDomain/…`): the auxiliary heater for heating, for the hot water tank and for the primary circuit, and the refrigerant circuit, also heating, cooling, hot water and pool, each a state (electrical power limitation, power guard, peak shaving; any other state the controller reports is shown as reported, camel case words joined with `_`). The meaning of the states is expected, untested on a real installation. Also every other power constraint state the controller reports (`/system/powerConstraints/…/status`): hot water reduction on alarm, the auxiliary heater, cooling, hot water and heating blocks, the power limit and the PV input of the external inputs, the source temperature stops for heating and cooling (too high, too low), maintenance mode, electrical power target, electrical power limitation, power guard and the auxiliary heater block by the user, each active or inactive (expected, untested on a real installation) |
| no, diagnostic | the controller's other internal signals (`/signals/…`) with numeric readings: unit taken from the reading, long-term statistics when that unit is one of a measurement (not for run and remaining times), meaning not documented in detail. A reading answered as free text (a signal or a documented reading without declared values) is a text sensor, shown as reported (at most 255 characters, a line break or tab as a space, control characters removed). Identifiers, addresses, keys (for example the energy-management link ID), names and network data are never offered; for a text also in any other spelling (lower case, compound or plural), like in the cloud. |

The enabled readings give what a hydraulic view of the heat pump shows: its
flow (TC1) and return, the source air (TL2), the fan and pump speeds and the
refrigerant circuit. After an update from 0.8.x they are enabled at the next
start, unless you disabled them yourself. Their entity IDs stay as they
were; TC1 and TL2 keep the IDs of their former names, for example
`…_additional_heater_flow_temperature` and `…_evaporator_temperature`.

The controller's signals are offered as follows. Signals reported as true or
false, also as declared TRUE/FALSE states, are on/off states (`on`/`off`, not
`true`/`false`); compressor, electric heater stages 1 to 3,
drip pan and crankcase heaters, primary heating pump (PC0), cooling, silent
mode (signal), low heating volume flow and an overheated inverter are enabled. The hot
water 3-way valve (VW1) and the 4-way valve (VR4) are enabled too and show the
position instead of on/off: VW1 *Heating* or *Hot water*, VR4 *Heating* or
*Cooling/defrost*. On a real heat pump (it does not cool) this matched
the recorded history of several days: VR4 was on during every defrost, also
during a defrost within a hot water charge, and off otherwise; VW1 was on
during every hot water charge and for the last one to three minutes of each
defrost, when the heat pump takes heat from the hot water side as well. The
on states of other outdoor units are not confirmed. A second compressor status, electric heater stage 4 and the
heating circuit pump (PC1) of heating circuit 1 are disabled. The hot water heat-up
(`SRC.IntDHW.HeatUpActive`) is an on/off state, disabled: the
controller declares it as off, heat and post-heat, and both heat and
post-heat show *On*. On a real heat pump it was on during every hot
water charge and off while the heat pump defrosted; post-heat was not seen.
Signals that declare named states without a unit are states; the current
heating/cooling status (signal), the heating/cooling state and the smart grid
mode are enabled, the holiday slots and other states disabled. A signal with
a unit stays a number: its named marker states (for example an open sensor)
show no value. Damped outdoor temperature, drip pan temperature (TA4), heat
output (thermal), the opening of the expansion valve VR1 and of the receiver
valve VR0 (%), the
compressor run times for heating, hot water and cooling (shown in hours) and
the flow rate (PC1) of heating circuit 1 are enabled. The compressor run times have
long-term statistics as a growing total, like the cloud's operating times;
after an update from 0.8.x the statistics start with the update, earlier
values stay in the history only. The compressor start delay is disabled.
Eleven signals that are a second source of a reading another entity already shows are named after it
with "(signal)", for example *Compressor speed (signal)*, *Return temperature
(TC0, signal)* or *Cylinder temperature (TW1, signal)* and *Outdoor
temperature (signal)*; they are disabled diagnostic entities with long-term
statistics where their unit is one of a measurement. The relay of the hot
water 3-way valve shows the valve position like VW1 (*Heating* or *Hot
water*). An
**Installation date** sensor is derived from the three installation date
signals (year counted from 2000); the parts stay available, disabled. A
date in the future or one that does not exist (the placeholder year
60 of a controller that was never given a date is 2060) shows as unknown. External
inputs and the room controller assignment are disabled states.

A signal reported in a pressure unit (`mbar`, `hPa`, `kPa` or
`Pa`, for example a pressure difference) shows its value with that unit as a
pressure, like one in `bar`. The value is shown as reported and never
converted; another spelling still shows the number without a unit. This is tested with synthetic
answers only and not verified on a real
system.

Three gateway states have texts in every language: the EEBus
status (`GWEEBUS.Status`), the EEBus commissioning
(`GWEEBUS.CommissioningStatus`) and the start-up check of the heat pump
(`SRC.CUHP.StartUpCheck`), with the states the reference gateway declares
(for example *Not commissioned*, *No EEBus connection (no trusted partner)*
or *In progress*). Only the shown texts change: name, unique ID, entity ID,
default activation and recorded states stay as they were. A state the
gateway declares in addition is shown as the gateway reports it.

On/off signals are enum sensors (`sensor.…` with the states `on` and `off`),
not binary sensors. Automations, templates or cards written for a
`binary_sensor.…` of such a signal need the sensor's entity ID and the states
`on`/`off`. A signal that the gateway no longer lists keeps its entity: it
becomes unavailable and the integration does not delete it, so its history and
settings stay for the case that the gateway lists the signal again.

A volume flow too low for its sensor to measure is reported by the device as
its declared low-flow state (for example `lowflow` with the value 65535). The
heat pump volume flow and the heating circuit 1 volume flow then show
"unknown" with the attributes `measuring_range: below` (shown as "Below
measuring range") and `reported_state: low_flow` (the state
the device reported instead of a value), so such a flow can be told apart
from a missing reading; a measured flow has no such attribute, and a
measured 0 stays 0. A volume flow read through the cloud access is treated
the same way when its reading declares the low-flow state: "unknown"
instead of 65535, with the same attributes.

A setpoint that the controller reports as its declared
"off" value (an entry `off` in its state list) shows "unknown" with the
attribute `reported_state: off` instead of the value, for sensors and
numbers alike; see [heating controls](heating-controls.md#a-setpoint-reported-as-off).

Two diagnostic binary sensors show the same as on/off, so the
time below the measuring range can be recorded: **Primary flow below
measuring range** follows the heat source's flow
(`/heatSources/hs1/pumpVolumeFlow`, else the signal
`SRC.SystemPumpVolumeFlow`), and **Heating circuit 1 flow below measuring
range (PC1)** follows `SRC.HC1.FlowCtrl.PumpVolumeFlow`. They are on while
the low-flow state is reported, off while a value is measured, and
unavailable without a current reading or with another device state (for
example an open sensor). They exist only where the flow reading exists on
the plant (a brine-to-water heat pump without a primary flow reading gets
no primary one), are disabled by default and send no request of their own.

The two setpoints the controller keeps for an energy manager
(`SRC.CUHP.EM.UsedLowerFlowTempSetp` and `SRC.CUHP.EM.UsedUpperFlowTempSetp`)
show the value the controller reports, 0 included, also while the energy
management status reports "not connected". On a real installation without an
energy manager both report 0 all the time, which most likely means that no
energy manager asks for a supply temperature.

When an existing entity of a signal gets its reviewed form, it keeps its
unique ID and entity ID; its device class, unit or state class may change. A
run time that was shown in seconds keeps that unit (choose hours in the entity
settings if you like); new ones start in hours.

The signal "Heat output (thermal)" matches the heat meter, so it is the
thermal heat output, not the electric power.

The names follow the wording of the controller's Info menu (MX400); a name
you set yourself stays:

- German: *Kompressor* instead of *Verdichter* in every name, as on the
  controller (for example *Kompressorlaufzeit Heizen*).
- English: *Drip pan temperature (TA4)*, like the *Drip pan heater (EA0)*;
  the hybrid manager's *4-way valve*.
- *Primary flow rate (PC0)* / *Volumenstrom primär (PC0)* for the flow of the heat source (`…/pumpVolumeFlow`), which
  its second source *Primary flow rate (PC0, signal)* repeats.
- The season signal `SC.SeasonOpt.Mode` is *Current heating/cooling status
  (signal)*: it repeats the cloud's current
  heating/cooling status.
- The hot water heat-up, the cylinder temperature and the outdoor
  temperature signals have names instead of *Signal SRC.…*.

The signals of heating circuit 1 are named in the group of the circuit, like
its other entities: *Heating circuit 1 – Flow rate (PC1)* (German *Heizkreis
1 – Volumenstrom (PC1)*), and the same for its pump, pump request, pump speed, supply setpoint,
requested and maximum supply temperature, current room setpoint and holiday
mode. The pump designation (PC1) and the note *(signal)* stay: they tell the
pump on the plant and the second source of a reading apart. Signals without a
reviewed meaning keep their signal path (for example *Signal
SC.HC1.FPD.Active*). The entity IDs follow these names
(see [Entity IDs follow the names](#entity-ids-follow-the-names)); names you
set yourself stay.

The same signals of further circuits and heat pumps (heating circuits 2 to 4,
hot water circuit 2, heat pump 2 and more, as the controller numbers them)
have the same form and default activation as those of heating circuit 1, hot
water circuit 1 and heat pump 1, and are named in the group of their circuit
or heat source: for example *Heating circuit 2 – Supply setpoint (signal)*,
*Hot water 2 – Holiday mode* or *Heat pump 2 – Drip pan temperature (TA4)*
(the group of heat source 2; a signal of heat pump 2 or a further one, and
each reading only the local access provides for heat source 2 or a further
one, such as *Heat pump 2 – Brine pressure*, is always named *Heat pump N*,
also before the type of the heat source is read).
The pump names of another heating circuit have
no pump designation (*Flow rate*, *Heating circuit pump (relay)*, *Pump
request*, *Heating circuit pump speed*): the PC1 designation belongs to
heating circuit 1. The signals of heating circuit 1, hot water circuit 1 and
heat pump 1 keep their names. Before, the signals of further circuits and heat
pumps were disabled diagnostic entities named after the signal (*Signal
SC.HC2.FlowTempSetp*); such an existing entity keeps its entity ID, and one
that is enabled by default now is not enabled by the update.

Heating circuit 1 has more named signals, each also for the further circuits:
*Dew point temperature* (the dew point the controller keeps for cooling, from
the humidity of a room controller), *Room temperature (second remote)*,
*Humidity (second remote)* and *Dew point temperature (second remote)* (a
second room remote of the circuit), *Supply temperature (mixing module)* (TC1
of the circuit's mixing module), all enabled; *Mixer position (signal)* and
*Pump request (mixing module)*, disabled diagnostic entities like other second
sources. *Siphon fill program active* (a gas condensing boiler after its
commissioning or a long standstill) is a disabled diagnostic on/off state. A
temperature that reports an error marker (for example without a humidity
sensor) shows unknown. An existing entity of these signals keeps its
activation; the update enables none of them. Their meaning follows the
manufacturer's manuals; I saw them in diagnostics of other installations, not
on my own.

Documented readings that had a name made from their path have names from the
specification: *Mixer position* (enabled), *Evaporator air temperature (TL1)*,
*Brine pressure* (bar), *Brine flow rate*, *Safety board status* and
*Fallback operation* (a text) are enabled; *Cylinder temperature top* and
*Heat source return temperature* are disabled, as they very likely show the
hot water temperature and the return temperature of the heat source again;
*Radio connection*, *Smart Function active* and *Power Guard active* are
enabled diagnostic entities; *Refrigerant
circuits online*, *Radio error*, *Radio pairing*, *Radio signal level*,
*RF connection lost since* (a text), *Firmware version* (a text) of a radio
device, *Room controller assignment (RHC)* and *Cooling block (input status)*
are disabled diagnostic entities; *Valve opening* and *Actuator power* of a
radio valve are disabled. Their units are not yet confirmed on a real system:
a reading in another unit, without a unit or with an unknown one shows its
number without a device class, as before. A reading the cloud offers as well
keeps the cloud's entity, as before, and has the same name from the cloud and
from the local access (*Power Guard* and *Smart Function* stay product names
in every language). Existing entities keep their entity IDs.

Two readings of the gateway are disabled diagnostic entities of the local
access, only where the gateway answers them: *Data processing progress* (in
percent) and *Internet time status* (*Available* or *Not available*: whether
the gateway has the time from the internet). The cloud refuses the internet
time status; where the cloud offers one of them, its entity stays.

Two refrigerant circuit names say what the sensors measure,
also where the controller's wording differs. The Info menu calls TR3 and
TR4 *Verflüssigertemp. Heizung* and *Verflüssigertemp. Kühlung*; the API
documentation calls them liquid pipe temperatures, and that is what they
read. The condensing temperature is the high-pressure temperature (JR1), the
evaporating temperature the low-pressure temperature (JR0).

- *Liquid line temperature heating (TR3)* / *Temperatur Flüssigkeitsleitung
  Heizen (TR3)*: the liquid refrigerant behind the
  water-side heat exchanger while heating. On a real heat pump it reads a little
  below JR1 and the condenser outlet water temperature (TC3).
- *Liquid line temperature cooling (TR4)* / *Temperatur Flüssigkeitsleitung
  Kühlen (TR4)*: the liquid line of the cooling
  mode. While heating, the sensor sits at the evaporator inlet; on a heat
  pump that does not cool, it then reads about the low-pressure
  temperature (JR0), below the air intake temperature (TL2).
- The system supply temperature, see [Gateway and system](#gateway-and-system).

Their entity IDs are `…_liquid_line_heating` and `…_liquid_line_cooling`;
TR3 is enabled, TR4 disabled.

Further names, again only for entities without a name of your own:

- *Heat source active* / *Wärmeerzeuger aktiv*: the
  reading (`flameStatus`) exists on boilers and heat pumps, so the name says
  neither burner nor compressor.
- *Heating temperature* and *Setback temperature* for the heating circuit
  sensors, as the number controls are named.
- *Heat output (thermal)* / *Heizleistung (thermisch)*, and *Receiver valve
  (VR0)* / *Sammlerventil (VR0)* (the reading is the signal
  `ReceiverValveActual`).
- *Silent mode* / *Flüstermodus* is the one term for the setting, its state
  and the signal (*Silent mode active (signal)*); *Season switching* /
  *Saisonumschaltung* for the select and the sensor. The two copies of the
  compressor state are *Compressor running (display signal)* and
  *Compressor running (heat pump signal)*.
- *Gateway ID*, *Software family*, *Variable tariff – support*, *iSRC
  installation status* and *Heat source type* next to *System type*.
- Controller signals whose meaning follows from their path and the recorded
  values have names instead of *Signal SRC.…*: the EEBus status and
  commissioning status, the external blocks of the auxiliary heater, heating,
  hot water and compressor, the maximum compressor speed, the buzzer, the
  controller operating time, the relays of the fan and the gas valves, the
  brine temperature and collector pressure switch flags, the compressor
  starts for cooling, the maximum supply temperature, the current room
  setpoint and the holiday mode of heating circuit 1, the modulation of
  the primary heating pump (PC0) and the eight holiday slots. They stay
  generic, disabled diagnostic entities. Signals whose meaning is open keep
  the signal path, for example two of the four *PermittedAirTemp/Temp* flags
  that report on/off for a temperature name (the other two have names, see
  below).

More controller signals have names instead of *Signal …*, again only for
entities without a name of your own. They stay generic, disabled diagnostic
entities. The names follow the manufacturer's manuals, the state names
the gateway declares and the readings recorded on a real installation; where
only the signal name speaks for a meaning, the name says no more than the
signal name.

- Hot water: *Hot water holiday mode* (states *None*, *Automatic
  (AUTO_SAT)*, *Off*, *On – eco*, *On – low*, *On – high*, as the gateway
  names them; which of them matches which holiday setting of the controller
  is not established), *Hot water extra active (setpoint logic)* and *(generator)*,
  *Hot water electric heater*, *Hot water circulation pump*, *Thermal
  disinfection hold timer*.
- Heat pump: *Compressor start-up sequence* (on for about a minute right
  before the compressor starts after a standstill, as recorded on a real
  installation; not before every start), *Compressor start temperature*, *Air purge mode active*,
  *Heating cable*, *Electric auxiliary heater active (display)*, *Auxiliary
  heater alarm input*, *Minimum cooling supply setpoint*, the four stops
  *Heating/Cooling stopped: outdoor temperature too high/too low*.
- Pumps and controller: *Pump PC0/PC1/PC2 connected to LIN bus*, *Heating
  circuit 1 pump request (PC1)*, *Controller start-up check*, *Controller
  relative time (minute counter)*.
- *Energy management lower/upper supply setpoint*.
- *Outdoor temperature above/below permitted range (heat pump)*: on/off
  flags for the permitted outdoor air range of the heat pump. They and the
  two other *Permitted* signals (`HighestPermittedTemp`,
  `LowestPermittedFlowTemp`, whose meaning is open and which keep the signal
  path) are on/off states in every form of the answer, never a temperature.
- Signals seen on a brine-to-water heat pump: *High-pressure switch*,
  *Summary alarm*, *Utility power block active (display)*, *Compressor
  setpoint*, *Heating circuit pump speed (PC1)* of heating circuit 1, *Heating system flow
  rate*, and the digital inputs *external cut-off*, *air pressure switch*
  and *oil temperature high*. The same controller serves several kinds of
  heat pump, so an input says nothing about the kind of the plant. The brine
  pump speed (`brineCircuit/pumpSpeed`) is *Brine pump speed*.

Signals whose meaning is open keep the signal path: `G3Relay`,
`IntDHW.DHURunning`, `SC.HC1.FPD.Active`,
`SC.HC1.RTSD.PreventionEcoModeActive`, `SC.DHW1.HolidayAutoTD`,
`SC.RTC.RelativeTimer`, the two *Permitted* signals above,
`SRC.AutoFillingActive` and the two `TimerStopHeatingSeason` signals.

The current heat demand (`/heatSources/actualHeatDemand`) reports `frost`
next to `ch`, `dhw` and none. It is shown as *Frost range*, not
*Frost protection*: on a real installation the heat pump reported
`frost` during normal heating whenever the outdoor temperature was below
about 6.5 °C and `ch` above it, at room and supply temperatures far from any
frost protection. In a longer recording (outdoor temperatures from about
0 °C to 13 °C) the switch followed the air intake temperature (TL2) of the
heat pump more closely: `frost` below about 5.5 °C and `ch` from about 6 °C
upwards while the refrigerant circuit was heating. During a defrost the value
is `ch` for about a minute, then empty, then `ch` again. What the
manufacturer means by it is not documented.

Some controllers also declare `ch_heat`, `ch_cool`, `dhw_exclusive`,
`dhw_nonexclusive` and `pool`. `ch_heat` shows as heating, the two `dhw_…`
entries as hot water; `ch_cool` and `pool` show as reported. An active entry
the device does not declare, or `ch_cool` or `pool` together with another
demand, makes the state unknown instead of *None*; only an empty list or an
empty entry means no demand. A controller that reports the heat demand as one
number (a percentage) gets a sensor with this number and its unit instead.

Checked against the recorded history of one heat pump (11 days with 14
defrosts, 5 hot water charges and one controller restart): the *Electric
auxiliary heater active (display)* signal was on exactly once, for one minute
at the end of a defrost, at the same time as *Auxiliary heater stage 3* and
followed within two minutes by the electric auxiliary heater energy counter
rising from 0 to 0.07 kWh; that confirms its name. The *Hot water electric heater* signal
stayed off during that minute and during every hot water charge. The
*Compressor start temperature* followed the outdoor temperature closely
(about 8 °C at 1 °C outdoors, 18 °C at 13 °C outdoors) and dropped to 0 °C
during the controller restart; it is a value that depends on the air
temperature, not a measured temperature. *Minimum cooling supply setpoint*
changed from 18 °C to 0 °C at the same restart and stayed at 0 °C. The
signal `SC.RTC.RelativeTimer` does not count: it stayed constant between
two controller restarts and jumped by 11,400 minutes at the restart. The
remaining named signals did not change their state in that period, so their
names rest on the signal names, the manuals and the declared states.

The outdoor unit's software version is the diagnostic sensor **Outdoor unit
software version**. It reads the module lists the integration
already reads (the cloud's system information, the local system
information), takes only a module whose role is `outdoor_unit` (from the
heat generator model table, or from its type number at its place, see
[heat generator models](#heat-generator-models); the product name of a documented outdoor unit (WLW MB AR,
AW OR-S/OR-T, CS3800i AW O-S/O-T, CS8800i AW O-T) in any spelling counts as
well, also without a hardware type), and shows its
version with its product name and hardware type (`null` when the module
reports none) as attributes; serial numbers are never read. It keeps its last
version over a restart. On a real installation with a split air-to-water
heat pump the version of the outdoor unit was found there; no controller
signal reports it. A setpoint of the pressure of the heating circuit pump
(PC1) is not available through the interface: neither the controller
signals, nor the documented local or cloud resources of a real
installation report one. Further settings that only the service menu
offers are listed in
[heating controls](heating-controls.md#values-only-available-in-the-service-menu).

Hybrid systems with an HM200 hybrid manager report additional readings of the
outdoor unit and the hybrid manager through the local access: temperatures of
the outdoor unit, heat pump supply and return, compressor and pump speeds,
valve position, compressor timers and run times, the smart grid mode (not
used, blocked, normal, preferred, forced; without a state list the numbers 0
to 4 in this order, as the controller declares them, not verified) and on/off
states such as defrosting or the 4-way valve. They are disabled by default and have not been verified on a
real system. The unit and states the gateway reports take precedence; a
reading that is either a temperature or an on/off state becomes one entity,
decided by its answer. Their compressor run times have long-term
statistics, like the other cumulative local run times; a lower count after a
reset of the device starts a new cycle, never a negative run time. They are
shown on the existing heating device.

Whether a hybrid system reports its volume flows in the same steps as a heat
pump alone is not established. The volume flows are therefore shown as the
gateway reports them, never rescaled. The diagnostics tell when a
system is detected as a hybrid system and mark its volume flows as
unverified (see [diagnostics](diagnostics.md)). If you have a hybrid system,
compare the volume flow shown in Home Assistant with the display of the
device and report the result.

The refrigerant circuit status also shows the states the gateway itself
declares (for example off, hot water, pool and pool heating), so it does not
read "unknown" while the heat pump is idle. Other local states also accept
the values their gateway declares.

Compare a few values with the heat pump display before relying on them; the
meaning of the technical readings follows the official local API
documentation.

### Sensor codes in entity names

The names of the readings that have a sensor code on the controller
display end with that code in brackets, in every language: *Description
(Code)*. The German names stay close to the wording of the display (*Zuheizer
Stufe 1*, *Leistung Zuheizer*, *Kompressor-Istdrehzahl*). A name you set
yourself stays.

| Code | Reading | Name (English) |
| --- | --- | --- |
| T0 | System supply, behind a buffer cylinder the heating side's flow (`/heatSources/actualSupplyTemperature`); only in a plant with a heat pump | System supply temperature (T0) |
| TC1 | Flow after the auxiliary heater | Primary supply temperature (TC1) |
| TC3 | Condenser outlet | Condenser outlet temperature (TC3) |
| TL2 | Air intake | Air intake temperature (TL2) |
| TW1 | Hot water cylinder sensor (local reading and its signal) | Cylinder temperature (TW1), Cylinder temperature (TW1, signal) |
| PC0 | Primary heating pump and its flow | Primary flow rate (PC0), Primary heating pump (PC0) |
| EA0 | Drip pan heater | Drip pan heater (EA0) |

A new installation gets entity IDs from these names, for example
`…_primary_supply_temperature_tc1` and `…_air_intake_temperature_tl2`. On an
installation updated from 0.8.x the primary supply temperature (TC1) keeps
an entity ID ending in `…additional_heater_flow_temperature` and the air
intake temperature (TL2) one ending in `…evaporator_temperature`. The liquid line temperatures keep the codes TR3 and TR4.

Not every plant measures the same with the same path. The system supply
temperature carries T0 only when a heat source reports itself as a heat pump
(heat pump type or source type); on a boiler without a low-loss header the
same path is the boiler's own flow, so the name stays *System supply
temperature* there. A few names have no code at all: the return of the heat source (`/heatSources/returnTemperature`, TC0 on
a heat pump but another sensor on a boiler) and the hot water temperature of
the cloud (the cylinder on most plants, but the outlet of a fresh water
station on others). The auxiliary heater stages are named *Auxiliary heater
stage 1* to *4* (*Zuheizer Stufe 1* to *4*) and the electric power
*Auxiliary heater power* (*Leistung Zuheizer*), as on the display.

<!-- site:dashboards -->

## Using the heat pump hydraulic card

The [Heat Pump Hydraulic Card](https://github.com/Sturmi77/heatpump-hydraulic-card)
for Home Assistant (`custom:heatpump-hydraulic-card`) has
a preset `bosch_buderus_heating`. The preset finds the entities by their
unique IDs in the entity registry and uses only enabled entities; entity
names, entity IDs and the language do not matter. The preset covers
installations with only the cloud, with the cloud and a local access, and
with only a local access; this needs version 0.19.0 or newer of the card
([pull request #408](https://github.com/Sturmi77/heatpump-hydraulic-card/pull/408)).
Older versions of the card use only cloud entities. The
updated preset was compared live on a real installation while the heat pump was
heating, and with recorded states for defrost, hot water and standby. With
only a local access it is untested on a real installation.

- The preset maps by unique ID, so changed display names do not affect it.
- On a new installation with a single heat pump, the total starts
  (`heatSources:numberOfStarts`) and the heat source total operating time
  (`heatSources:workingTime:totalSystem`) are created disabled, so the
  preset no longer lists them under the additional values. The starts and
  run time tiles use the heat source's own counters
  (`heatSources:hs1:numberOfStarts:total`, `heatSources:hs1:workingTime:total`),
  which stay enabled. Existing installations keep their entities.

A manual configuration under `entities:` overrides the preset. These
entities suit the card keys on a heat pump with a local access (the entity
IDs depend on your installation):

| Card key | Entity |
| --- | --- |
| `flow` | Primary supply temperature (TC1) |
| `return` | Return temperature (the main entity, not its `… (cloud)` or `… (local)` copy) |
| `hc_flow` | System supply temperature (behind a buffer cylinder, the heating circuit flow) |
| `hc_setpoint` | Current supply setpoint |
| `compressor` | Compressor running (display signal) |
| `valve` | Hot water 3-way valve (VW1) |
| `status` | Refrigerant circuit status (`defrost` shows the defrost) |
| `power` | Compressor electric power and electric heater power |
| `heat` | Heat output (thermal) |
| `heater` | Electric heater power |
| `volume` | Primary flow rate |
| `hc_volume` | Heating circuit 1 – Flow rate (PC1) |
| `hc_pump` | Heating circuit pump |
| `fan_speed` | Outdoor unit fan speed (PL3) |
| `source_in` | Air intake temperature (TL2) |
| `hot_gas` | Hot gas temperature (TR6) |
| `evap_temp` | Low-pressure temperature (JR0) |
| `cond_temp` | High-pressure temperature (JR1) |
| `suction_temp` | Suction line temperature (TR5) |
| `liquid_temp` | Liquid line temperature heating (TR3) |
| `eev` | Expansion valve VR1 |

The refrigerant circuit temperatures for the details are enabled by default,
after an update from 0.8.x as well, unless you disabled them yourself. TC1
and TL2 keep the entity IDs of their former names
(`…_additional_heater_flow_temperature`, `…_evaporator_temperature`).

<!-- site:catalog-2 -->

## Energy counters

All values are cumulative energy in kWh, not instantaneous power.

| Entity | HA type | PointT resource / subvalue | PointT reports writable | Controllable in HA | Polling |
|---|---|---|:---:|:---:|---:|
| Heating – Heat produced | Sensor | `/heatSources/emon/chConsumption` → `outputProduced` | No | No | 5 min |
| Heating – Heat pump electricity consumption | Sensor | `/heatSources/emon/chConsumption` → `compressor` | No | No | 5 min |
| Heating – Electric auxiliary heater consumption | Sensor | `/heatSources/emon/chConsumption` → `eheater` | No | No | 5 min |
| Heating – Electricity consumption | Sensor | `/heatSources/emon/chConsumption` → `electricity`, otherwise `compressor + eheater` | No | No | 5 min |
| Cooling – Cooling energy produced | Sensor | `/heatSources/emon/coolingConsumption` → `outputProduced` | No | No | 5 min |
| Cooling – Heat pump electricity consumption | Sensor | `/heatSources/emon/coolingConsumption` → `compressor` | No | No | 5 min |
| Hot water – Heat produced | Sensor | `/heatSources/emon/dhwConsumption` → `outputProduced` | No | No | 5 min |
| Hot water – Heat pump electricity consumption | Sensor | `/heatSources/emon/dhwConsumption` → `compressor` | No | No | 5 min |
| Hot water – Electric auxiliary heater consumption | Sensor | `/heatSources/emon/dhwConsumption` → `eheater` | No | No | 5 min |
| Hot water – Electricity consumption | Sensor | `/heatSources/emon/dhwConsumption` → `electricity`, otherwise `compressor + eheater` | No | No | 5 min |
| Heat pump of a hybrid system or of a plant with several heat sources: heating and hot water – Heat produced, Heat pump electricity consumption and the other counters the collection reports (named with the number of their heat source, for example *Heat pump 2 – Heating – Heat produced*; with a single heat source none: the counters above show the same values; they stay when anything hints at a hybrid system or a boiler, such as a hybrid system or heat source type, a hybrid manager or a burner part in the gateway's collection; without an entity they are read only while a calculation needs them, see [request behavior](request-behavior.md#normal-polling-and-request-savings)) | Sensors | `/heatSources/{hs}/emon/chConsumption`, `/heatSources/{hs}/emon/dhwConsumption` → `outputProduced`, `compressor`, … | No | No | 5 min |
| Total – Heat produced | Sensor | `/heatSources/emon/totalConsumption` → `outputProduced` | No | No | 5 min |
| Total – Heat pump electricity consumption | Sensor | `/heatSources/emon/totalConsumption` → `compressor` | No | No | 5 min |
| Total – Electric auxiliary heater consumption | Sensor | `/heatSources/emon/totalConsumption` → `eheater` | No | No | 5 min |
| Total – Electricity consumption | Sensor | `/heatSources/emon/totalConsumption` → `electricity`, otherwise `compressor + eheater` | No | No | 5 min |
| Total – Environmental energy (calculated) | Sensor | `/heatSources/emon/totalConsumption` → `outputProduced - compressor - eheater` | No | No | 5 min |
| Heating – Environmental energy (calculated) | Sensor | `/heatSources/emon/chConsumption` → `outputProduced - compressor - eheater` | No | No | 5 min |
| Hot water – Environmental energy (calculated) | Sensor | `/heatSources/emon/dhwConsumption` → `outputProduced - compressor - eheater` | No | No | 5 min |
| Pool – Environmental energy (calculated) | Sensor | `/heatSources/emon/poolConsumption` → `outputProduced - compressor - eheater` | No | No | 5 min |

Calculated environmental energy is created only when all three required raw
values are present and valid, for the total, heating, hot water and pool (the
same formula in each area). The entities of
heating, hot water and pool are disabled by default; cooling has no
environmental energy. A negative or incomplete result is not exposed as a
measurement and does not start a new meter cycle. If the collection reports
burner energy above zero, or a hybrid manager is detected, the heat of the
boiler is not separated from the heat pump's, so the value is unknown with the
attribute `reason: burner_share` (in German: Umweltenergie und Arbeitszahlen
sind dann unbekannt, weil der Kesselanteil nicht bekannt ist). Where the heat
pump reports its own heat and electricity counters under its heat source
(`/heatSources/hs2/emon/totalConsumption` and the heating and hot water
collections), the value is that heat minus that electricity instead, with the
attribute `basis: heat_pump_counters` (in German: bei eigenen Zählern der
Wärmepumpe wird Umweltenergie aus deren Wärme und Strom berechnet); see
[Calculated values](calculated-values.md). The entity
exists on such a hybrid system also when the gateway's collection reports no
`compressor` and `eheater` parts at all (it counts the boiler's heat, burner
and auxiliary electricity, #138): it is created when the heat pump's own
collection of the same mode reports heat and electricity, enabled for the total
and disabled for heating and hot water as above, under the same unique ID.
A user with a heating and cooling heat pump confirmed (discussion #111) that the heating and hot water values equal the user's own
calculation to the last digit and that the total equals both plus the cooling
energy.

The total-electricity entity reports `value_source: direct` when PointT
provides `electricity`. When it falls back to the complete sum of `compressor`
and `eheater`, it reports `value_source: calculated` and documents the formula
in its `calculation` attribute. Its entity name remains stable because the
source may change between responses. A heat source's own collection
(`/heatSources/hsN/emon/...`) that reports no `eheater` part at all counts
`compressor` alone (the heat pump of a hybrid system has no electric heater,
#138): it gets no separate electricity entity, the compressor entity is its
electricity (also for the statistics of the performance factors), and an
electricity entity created before the first reading shows the compressor
(`calculation: compressor`).

### Auxiliary heater values are calculated

*Auxiliary heater power* (`/heatSources/eHeater/powerElecActual`, and its
coarse reading) and the *Electric auxiliary heater consumption* counters
(`eheater` in `/heatSources/emon/…`) are not measured. The controller
calculates them from the stage it switches on and the rated power of the
heater (stage × rated power) and adds them up over time. They show the power
the controller asks for, not the power that flows: with the heater's circuit
breakers or its safety cut-out off, the controller still shows 3, 6 or 9 kW
and still counts the energy. On my plant, with the heater's breakers off, an
extra hot water charge showed 3 → 6 → 9 kW for about 20 minutes and the hot
water counter of the heater rose by 2.62 kWh, while the tank heated up no
faster than without the heater. The electricity entities that include
`eheater`, the current COP and the performance factors carry the same
calculated share (see [Calculated values](calculated-values.md#current-cop)).
For the real consumption of the heater, use an energy meter in its circuit.
Names, units and entity IDs stay as they are.

On a boiler or a hybrid system (the collection reports a `burner` part, a
hybrid system is detected, or the plant kind is `boiler` or `hybrid`), a
total electricity taken directly from the collection's `electricity` part is
the boiler's own auxiliary electricity: it is named, for example, **Total –
Boiler auxiliary electricity** (in German *Kessel-Hilfsstrom*) and carries
the attribute `heat_generator: boiler`. The burner part is named **Burner**
(in German *Brenner*) and carries the same attribute. A heat pump's
electricity, also one summed from `compressor` and `eheater`, keeps its
name. The name follows the detection when the entity is set up (after a
reload); entity IDs and statistics stay the same, and a name of your own
stays.

On a hybrid system (a hybrid manager or hybrid system is detected, or the
plant kind is `hybrid`) the heat produced of the gateway's collections of
total, heating and hot water is the boiler's heat; the heat pump counts its
own under its heat source. These three entities are named
after the boiler, for example **Boiler – Total – Heat produced** (in German
*Kessel – Gesamt – Erzeugte Wärme*), and so are their period entities and
statistics (see [plant recordings](recordings.md#the-heat-pump-of-a-hybrid-system)).
Unique IDs stay; the entity IDs follow the names, on an existing installation
once with the update to 0.9.3 (see [Entity IDs follow the names](#entity-ids-follow-the-names)),
and a name of your own stays. A boiler alone and a heat pump keep the names.

### Energy estimated from current power

Some appliances report a heat source's current power
(`/heatSources/{hs}/actualPower`, kW) but no consumption or energy counter.
For each such heat source, and only when neither the heat source nor the
plant has a native counter (`…Consumption` or `emon/…`), the integration
creates **Energy (estimated from current power)**. It adds up the reported
power over time (a left Riemann sum: each reading counts until the next one)
and reports kWh with the state class `total_increasing`. The attributes state
that the value is an estimate, the method, the polling interval and the
longest gap that is still counted.

It is an estimate, not a meter reading:

- Its accuracy depends on the polling interval; short changes between two
  readings are not seen.
- Two readings are only combined when they are at most three polling
  intervals and at most 30 minutes apart. Across a longer gap, an unavailable
  or expired reading, an error value, negative power, or a change between the
  local and the cloud reading, nothing is counted; the total stays where it
  was and counting starts again with the next reading.
- It is not confirmed whether the reported power is the fuel input (for
  example gas) or the delivered heat. The name therefore says neither.
- The total never decreases and survives restarts; the first reading after a
  restart only sets the new starting point.

The entity is disabled by default and counts only from the moment it is
enabled; earlier periods cannot be filled in. To use it in the energy
dashboard, enable it, wait for the first statistics (up to one hour), and add
it, for example, under gas consumption, which accepts kWh. I have not yet
confirmed this entity on a real device.

<!-- site:energy-dashboard -->

## Energy dashboard

Which entities to use in the Home Assistant energy dashboard (**Settings →
Dashboards → Energy**):

| Purpose | Entity | State class |
|---|---|---|
| Electricity of the heat pump (**Individual devices**) | **Total – Electricity consumption**; for the split, **Heating – Electricity consumption** and **Hot water – Electricity consumption** | `total_increasing` |
| Electric auxiliary heater alone | **… – Electric auxiliary heater consumption** | `total_increasing` |
| Gas of a boiler on a K30/K40 gateway whose energy counters report a burner part | **… – Burner** (under gas consumption, kWh) | `total_increasing` |
| Gas, where the appliance reports only current power | **Energy (estimated from current power)** (see above) | `total_increasing` |
| Wallbox | **Total charged energy** (see [wallboxes](pointt-wallboxes.md)) | `total_increasing` |
| Heat produced | **… – Heat produced** | `total` |
| Heat produced without the defrost dips | **Net heat heating/hot water/pool (calculated)**, disabled by default (see [calculated values](calculated-values.md#net-heat-counters)) | `total_increasing` |

Notes:

- The heat counters have the state class `total` and not
  `total_increasing` because the produced heat falls briefly while the heat
  pump defrosts. With `total_increasing` such a dip would count as a new
  meter cycle. Home Assistant records the dip as a small negative amount, so
  the dashboard can show small negative hourly values of the heat. Heat is
  not electricity: the dashboard's grid and gas fields are not the place for
  it, and the net heat counters give the same figures without the dips.
- If the source counter of a `total_increasing` entity falls to a lower value
  after a reset or a device replacement, Home Assistant starts a new meter
  cycle and records no negative consumption. For a `total` entity such a
  reset appears as one large negative amount; correct it in **Developer tools
  → Statistics** (adjust the sum of that statistic). A single low or zero
  reading is not taken for a reset (see above).
- A new or newly enabled entity appears in the dashboard's selection after its
  first statistics, which can take up to an hour. Earlier periods cannot be
  filled in.
- Use your grid meter as the grid consumption of the dashboard. The
  heat pump's electricity is part of it; add it only as an individual device,
  not as a second grid source.
- Gas boiler: add one gas source only. Where the energy counters report a
  burner part, use **… – Burner**; the estimate from the current power exists
  only where there is no such counter. The *Burner energy* period entities of
  the recordings (yesterday, month, year) have no state class and do not
  belong in the dashboard. The boiler's auxiliary electricity
  (**… – Boiler auxiliary electricity**) is electricity, an individual device
  at most. The cloud energy history of room controllers (`/energy/history`)
  is not read on K30/K40 gateways: no plant I know of reports it there.
- The energy counters of K30/K40 gateways come from the cloud in whole kWh,
  and the cloud's hourly values can arrive one to two hours late. The
  dashboard's last hours can therefore look low and catch up later, and a
  day can differ from the appliance's display by about 1 kWh.

### Starts per day and CO2 with Home Assistant's own tools

I add no entity for these; Home Assistant can work them out from the entities above.

- **Starts per day:** create a **Utility Meter** helper (**Settings → Devices &
  services → Helpers → Create helper → Utility Meter**) with the
  **Number of starts** counter of the heat source as input sensor and a daily
  reset cycle. Its state is the number of starts since midnight, and the
  value of the last cycle is kept as an attribute. Many starts per day with
  short run times point to cycling.
- **CO2:** the energy dashboard shows the CO2 share of the grid electricity
  when you add a CO2 signal source (for example the *Electricity Maps*
  integration of Home Assistant) in the dashboard's grid settings. This
  integration calls no external service for that and has no account or key
  for it. The heat pump's electricity is part of the grid consumption you
  entered there. A fixed CO2 factor per heat source is not offered; a CO2
  signal source in the energy dashboard reflects the actual grid mix.

<!-- site:catalog-3 -->

## Calculated values

The activity of each heating circuit (also the `hvac_action` of the
climates), the defrosts of a heat pump, net heat counters without the
defrost dips, the average run time per start, the supply above its
setpoint, the current COP, the performance factors per period, the
primary circuit spread, the air quality level of a ventilation zone and the
state of a solar circuit are worked out from readings the integration reads
anyway. Each
entity is named "(calculated)" and lists its inputs in `derived_from`. See
[Calculated values](calculated-values.md) for the rules, the defaults and
their limits.

## Optional capabilities

The following read-only families are probed from a bounded path catalog. They
are not assumed to exist. A missing path,
HTTP 403/404 response, or incompatible value type creates no entity and no
recurring request. New fields remain diagnostic until their semantics have
been confirmed on physical equipment.

| Area | PointT resources | Typical entities | Polling |
|---|---|---|---:|
| Heating circuit | `/heatingCircuits/{hc}/actualHumidity`, `actualSupplyTemperature` (or `actualSupplyTemp` where the circuit lists it), `roomtemperature`, `awayTemperature` | Humidity and temperature sensors | 60 s |
| Heating-circuit boost | `boostMode`, `boostDuration`, `boostRemainingTime`, `boostTemperature` | Boost state, duration, remaining time, and temperature | 60 s or 5 min when writable |
| Heating-circuit cooling | `cooling/controlType`, `operationMode`, `outdoorThreshold`, `roomTempSetpoint`, `manualRoomSetpoint`, `temporaryRoomSetpoint`, `temperatureLevels/on` | Cooling status, thresholds, and setpoints | 60 s or 5 min when writable |
| Heating-circuit details | `openWindowDetection/enabled`, `openWindowDetection/status`, `operationSetpoints`, `pumpModulation`, `setpointOptimization`, `suWiThreshold`, `suWiCoolingThreshold`, `temporaryRoomSetpoint` | Status, modulation, thresholds, and structured scalar values | 60 s to 15 min |
| Domestic hot water | `/dhwCircuits/{dhw}/manualsetpoint`, `operationSetpoints`, `learningWeek`, `safetyTemperature`, `waterTotalConsumption` | Setpoints, configuration, and consumption | 5 to 15 min; consumption 5 min |
| Fresh-water station | `currentFriwaSupplyTemperature`, `friwaPrimaryPumpModulation`, `inletTemperature`, `outletTemperature`, `outTemp`, `volumeFlow`, `numberOfShowersAvailable` | Temperatures, pump output, flow, and available showers | 60 s |
| Hot-water service sensors | `/dhwCircuits/{dhw}/sensor/{name}` | Air-box, flue-gas, tank, and heat-exchanger temperatures; pressure, fan, gas, and water flow | 60 s to 15 min |
| Heat source | `/heatSources/{hs}/electricityTotalConsumption`, `operationHours`, `emon/totalConsumption` | Electricity, operating hours, and per-source energy counters | 5 to 15 min |
| Hybrid system | `/heatSources/hybrid/*`, `/system/energyTariff/*` | Active source, bivalence point, strategy, outdoor state, variant, and reminder state, and the energy prices; a strategy select and price numbers (electricity, gas, oil, and the feed-in tariff, which is `energyTariff/pv`) when the cloud reports them writable (a missing limit counts as 0 or 1000); gas and oil follow the gateway family and the heat source type, the strategy offers two basic strategies without a list, and an XCU on an old K30/K40 firmware locks both with a repair notice; the strategy is enabled by default, the prices stay disabled; the bivalence point as a number and the energy price reminder as a switch with a date (tomorrow or later), all disabled, where the cloud reports them writable; writing the electricity price is confirmed on a real installation, the other controls are expected but untested (see [heating controls](heating-controls.md#hybrid-systems-strategy-and-energy-prices)). On a room controller of a hybrid the low-noise mode `/heatSources/hybrid/lowNoise/shortcut`: a sensor and, where writable, a mode select and a duration number, both enabled by default (see [heating controls](heating-controls.md#hybrid-systems-on-a-room-controller-low-noise-mode)) | 60 s to 15 min; read-back after a change |
| Pool via heat source | `/heatSources/poolTemperature`, `poolSetpointTemperature`, `poolStatus` | Pool temperature, target, and state; the target as a number (enabled by default) when the gateway reports it writable with limits (see [heating controls](heating-controls.md#silent-mode-low-noise-operation-and-pool)) | 60 s |
| System | `/system/healthStatus`, `appliance/*`, `iSRC/installationStatus`, `sensors/temperatures/*` | Health, equipment metadata, installation status, and temperatures | 60 s (the outdoor temperature `outdoor_t1` 15 min) or startup only |
| Noise and power | `/system/lowNoise/*`, `silentMode/*`, `powerGuard/active`, `powerLimitation/active` | Operating state, configured time/duration, power reduction, and a capability-gated Silent Mode select; numbers for the power reduction and the start and stop time of the silent mode window, a low-noise mode select and a low-noise duration number, enabled by default and only when the gateway reports them writable with limits or a list (see [heating controls](heating-controls.md#silent-mode-low-noise-operation-and-pool)) | 60 s to 15 min; read-back after a change |
| Variable tariff | `/system/variableTariff/ch/*`, `dhw/*`, `currentPriceCatagorization`, `priceInfo`, `tariffId` | Current category, optimization state, price-dependent setpoints, and status; the writable settings as controls (mid-, low- and high-price setpoints as absolute numbers, four switches, the tariff only with a list), the two optimisation switches enabled by default, the others disabled; a button to sign the tariff off (disabled); the price list as one sensor per part of the current entry (the price enabled with the prices of the day as an attribute, the others disabled; the list of the day also read once a day with `?interval=`) and the current price level as low, neutral or high; expected but untested (see [heating controls](heating-controls.md#variable-electricity-tariff)) | 60 s to 15 min; read-back after a change |
| Solar | `/solarCircuits/{sc}/collectorTemperature`, `dhwTankBottomTemperature`, `dhwTankTemperature`, `maxCylinderTemperature`, `maxTemperatureReached`, `pumpModulation`, `solarYield` | Temperatures, pump output, limit state, and yield; the tank temperature a solar circuit reports (`dhwTankTemperature`) is read as an optional value and shown as **Solar tank temperature** (enabled, °C; expected, untested on a real installation) | 60 s; yield 5 min |
| Pool | `/pool/currentTemp`, `setpointTemp`, `enabled`, `additionalHeater/poolMode` | Temperature, target, enabled state, and auxiliary-heater mode; a target number (°C, reported limits and step) and an on/off switch when the cloud reports them writable (the switch only for exactly `on`/`off`); also a select for the pool mode over the values the gateway lists (enabled by default) | 60 s to 15 min; read-back after a change |
| Ventilation | `/ventilation/operationModes/manual/fanSetpoint`, `/ventilation/{zone}/*` | Fan levels, filter time, air-quality/humidity limits, mode, and supply temperature; an operating mode select (enabled by default; only the modes the unit lists, see [ventilation](heating-controls.md#ventilation-operating-mode-and-filter-time)) and a maximum filter run time number (disabled), both when the cloud reports them writable; a summer bypass release switch (`summerBypass/enable`, the manual release, not the flap position) and a summer bypass duration number, both disabled, expected, untested on a real installation; a number for the air flow of each level and selects for the air quality and humidity demand, all disabled, when the cloud reports them writable (expected, untested on a real installation); on an iCom gateway or a ModBus bus the ventilation is read only and has none of these controls (see [ventilation](heating-controls.md#ventilation-operating-mode-and-filter-time)); the exhaust fan level is a read-only sensor, and the read-only demand, air-quality, humidity and temperature readings are disabled diagnostic sensors | 60 s to 15 min; read-back after a change |
| Room zones | `/zones/{zone}/*` | Average temperature/humidity, target, child lock, heating/cooling mode and temporary setpoint; a climate entity per zone and a "Clear temporary setpoint" button (see [zone controls](zone-controls.md#zone-climate)); the child lock reads as Active/Inactive, a **Child lock** switch (enabled by default, only when the controller reports the path as writable with exactly these two values) and humidity placeholders (`0`, `-1`, `255` …) show as unknown (see [zone controls](zone-controls.md#child-lock-and-humidity)) | 60 s to 15 min; read-back after a change |
| Room devices | `/devices/{device}/*` | Room temperature/humidity, battery, connection state, errors, and static device information; a **Battery low** binary sensor (diagnostic, enabled), a **Radio signal** sensor in dB (diagnostic, disabled) and **RF connection lost since** as a timestamp (unknown while the controller reports its placeholder); on a zone controller the entities are named after the device's zone (see [zone controls](zone-controls.md#radio-room-devices)); a radio signal without a unit is read in dB; the zone of a device, the registered radio devices per device kind and the actions for zones are described in [zone controls](zone-controls.md#names-symbols-and-radio-devices-of-the-zones) | Temperature and humidity in turn every 1 to 5 minutes ([radio devices read in turn](request-behavior.md#radio-devices-read-in-turn)), other values 5 min to startup only |
| Photovoltaics | `/pv/enable`, `/pv/surplusAvailable` | Enabled and surplus states | 60 s to 15 min |

The filter reset of a ventilation unit is not offered as a control.

Known percentage resources receive a semantic Home Assistant device class only
when both their exact PointT path and `%` unit match. This covers heating-circuit,
zone, room-device, and ventilation humidity values as well as room-device battery
levels. Pump modulation, fan output, radio signal, update progress, and power
reduction remain generic percentages because they represent different physical
or technical meanings. Bosch and Buderus use the same PointT paths; an entity is
still created only when the connected installation actually exposes the path.

The catalog does not automatically turn a newly discovered writable field into
a Home Assistant control. Controls require a separate allowlist, safe limits,
an exact value mapping, and a successful write/read-back test.

Three optional resources are released as controls after their live contracts
were confirmed on a real K40 installation. Silent Mode requires the complete
`off`, `auto`, `on` value set. Auxiliary heater operation mode requires
`off`, `manual`, `auto`. Maximum supply temperature requires complete numeric
PointT limits within the broad plausibility range of number controls. Matching read-only sensors remain available as disabled
diagnostic entities; the maximum-supply-temperature number is also disabled by
default because it changes an installer-level limit.

The plant's own `/recordings/...` are shown as period entities (yesterday,
previous and current month and year) and can be imported into the long-term
statistics on request; see [Plant recordings](recordings.md).

## Sensitive diagnostic values

Serial number, gateway UUID, country (also the heat pump country of an iCom
gateway with a heat pump), and sanitized system information are created as
diagnostic entities disabled by default. They appear only when the
user deliberately enables them. The System information entity never
includes the place fields (`Tok`) of `/system/info`; the place and type
number of each component appear only in the attribute `components` of the
heat generator sensor. The Wi-Fi signal strength, IP and MAC addresses, the
acceptance of the terms of use, the system time and the completed setup steps
are disabled diagnostic sensors as well; their values are kept out of the
diagnostics and of the stored list of discovered readings. Wi-Fi network names
and lists, license text, radio identifiers, keys and additional administrative
data remain completely excluded.
Container resources are used only for dynamic discovery.

The identification key of the gateway (`identificationKey`) gets no entity,
although the integration otherwise reads every value: as an entity it would
be kept in the history, in backups and in diagnostics. The pairing window
for radio devices (`/devices/inclusionTime`) is neither shown nor opened: an
open window lets new radio devices into the system, so pairing stays in the
app.

The **System information** state is a short text made from the product or
module name and version, for example `K40 · Version 15.00.01`. Additional
sanitized details are attributes on the same entity. The resource is read only
at startup.
