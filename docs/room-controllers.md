<!-- site:en -->

# Room controllers (TC100.2, CT200)

Room controllers of the RRC 2.0 platform, such as the TC100.2 and the CT200,
connect only through the cloud. The integration recognises them by their
resources (device type `rrc2`, product type `RRC 2.0` or RRC zones), never by
a model name. This page describes what the integration offers for them in
0.9.0-alpha.5, what has been confirmed on a real controller and what is
expected but untested. The technical details of the zones, schedules and
discovery are in [RRC zones and schedules](rrc-zones-and-schedules.md).

## What is confirmed

So far a TC100.2 has confirmed with this integration:

- with 0.9.0-alpha.4: the zone readings (room temperature, active setpoint,
  zone names), switching a zone between manual mode and the schedule
  (`userMode` `manual`/`clock`) and changing the manual setpoint of a zone;
- with 0.9.0-alpha.5 (controller firmware 05.04.00, a system with five
  zones), the following changes, each checked in the manufacturer's app and
  set back afterwards:
  - switching the program of a zone and back;
  - a temporary setpoint in the schedule mode, and its clear button; Home
    Assistant showed the new target after about a minute;
  - the climate to `heat` with a target and back to `auto`: the mode changed
    first, then the target;
  - turning the open window detection of a zone off and on;
  - creating a one-day absence in the calendar and deleting it again;
  - the hot water mode `ownprogram` → `high` → `ownprogram`;
  - the boost on and off;
  - the away mode on and off; while it was on, a new zone target was refused
    with the message that the away mode is active;
- with 0.9.0-alpha.5 as well: the discovery completes, and every zone gets
  its program select with the program names from the controller;
- with 0.9.0-alpha.6: the **Advance next switch point** button, checked in
  the manufacturer's app; the follow-up reading after a zone change shows in
  the diagnostics six to eight seconds after each change;
- readings that look right with 0.9.0-alpha.5: the climate of each zone with
  its next setpoint and zone status, the window sensors, the system pressure,
  the outdoor temperature, the humidity, the display and cause code, the
  boost settings, the away temperature, and the hot water mode and
  temperature. The eight radiator thermostats of that system appear as
  separate devices in the right areas, with their battery and valve state.

Everything else on this page is **expected, untested**: it is built and
tested with simulated data in the shapes of the observed TC100.2 answers and
of constructed controller data, but nobody has tried it on a real controller
yet. The CT200 as a whole is expected, untested. The diagnostics name the
changes confirmed above for their function group
(`confirmation: partly_confirmed`, `confirmed_functions`,
`confirmed_on: tc100_2`); every other group stays
`confirmation: unconfirmed`. A confirmation on the TC100.2 does not confirm
a CT200. I would be glad about reports from owners, ideally with a
diagnostics download (see [diagnostics](diagnostics.md)).

| Function | Status |
| --- | --- |
| Zone readings, manual/schedule mode, manual setpoint | Confirmed on a TC100.2 |
| Mode together with a target (`heat` with a target, back to `auto`) | Confirmed on a TC100.2 |
| Temporary setpoint and its clear button | Confirmed on a TC100.2 |
| Advance next switch point | Confirmed on a TC100.2 |
| Reading the follow-up values about five seconds after a zone change | Seen in the diagnostics of a TC100.2 |
| Zone details: next setpoint, zone status, window sensor | Readings look right on a TC100.2 |
| Zone details: minutes until the next setpoint, valve opening, optimum start | Expected, untested |
| Open window detection of a zone | Off and on confirmed on a TC100.2 |
| Open window detection of the system, its duration and temperature | Expected, untested |
| Away mode | On and off confirmed on a TC100.2, also the refused zone target while it is on; the away temperature reading looks right |
| Zone locks for standby, zone or communication errors | Expected, untested |
| Program selection | Confirmed on a TC100.2, with the program names on every zone |
| Editing switch points | Expected, untested; the program form of a TC100.2 (with `name`, day programs without the weekday) is accepted from 0.9.0 |
| Absence calendar | Creating and deleting a one-day absence confirmed on a TC100.2; changing an event and special days expected, untested |
| Boost | On and off confirmed on a TC100.2; the boost settings readings look right |
| Fireplace function | Expected, untested |
| Hot water | Changing the mode (`ownprogram`, `high`) confirmed on a TC100.2; mode and temperature readings look right; the other hot water settings expected, untested |
| Heating circuit settings | Expected, untested |
| System readings | Display and cause code, system pressure, humidity and outdoor temperature look right on a TC100.2 |
| Fault and maintenance sensors | Expected, untested |
| Energy history in the statistics | Expected, untested |
| Radio devices | Devices, areas, battery and valve state look right on a TC100.2 |
| Settings of the radio devices | Expected, untested |
| CT200 (every function) | Expected, untested; no local access |

## How changes are written

Every change goes through the same path: the integration reads the current
value and its limits again, refuses a value outside them before sending,
sends the change exactly once and reads it back after 1, 2, 4 and 8 seconds.
A room controller applies a change with a delay. If it has not confirmed the
change by then, a message says that the change was sent but is not
confirmed yet; a later regular reading that shows it counts as confirmed.
A change is never resent on its own.

For every room controller setting, "reads again" means one request to the
controller right before the change, also when the last poll is only a few
minutes old. A changed value does not block the change; a setting that is
now unavailable or not used is refused, and the entity shows the new state
at once. If this read fails, nothing is sent and the last reading stays.

The controller marks each setting as used and available:

- **Not available** (whether used or not): the setting gets no control; an
  existing entity becomes unavailable.
- **Available but not used:** the control stays visible with its value, but
  a change is refused before anything is sent, like in the EasyControl and
  MyMode apps, which lock such a setting. A message names the setting (away
  mode, open window detection, hot water, a radio device or another
  setting). An example is the open window detection of a zone
  that the controller does not use at the moment.
- The settings of the **heating circuit** do not depend on "used": a setting
  that is not used stays changeable, and one that is used but unavailable
  stays visible and is locked with a message that names the heating circuit.
  The season mode and the setpoint optimization are the exception: they
  follow the two rules above, so a setting that is not available has no
  control and one that is not used stays visible and refuses a change
  unsent. The heating mode of a zone keeps its own rule (locked, for example
  while the system cools).

Readings are not affected by these flags. All of this is expected,
untested: which settings a real controller marks as not used, and when, is
still to be confirmed.

If a change stays unconfirmed, its value is read again with the next
regular cycle (within a minute) instead of with its own, slower group, so a
zone's target control is back quickly. If the controller ends a replaced
temporary setpoint at once, its reading of 0 stays valid and is shown.

A confirmed change of a zone (its target, temporary setpoint, mode, program
or open window detection) also changes values the controller works out
from it: the active setpoint, the zone status, the next setpoint, the
minutes until it and the zone list. They are read once about five seconds
after the change instead of only with the next regular cycle about a minute
later. Several changes in a row share this one read, which follows the last
of them. It runs as part of a regular cycle, so a pause after a rate limit
or the protection pause holds it back until the cloud can be read again;
nothing is written again. *Expected, untested:* whether a controller has
taken over the new values after five seconds; if not, the next regular
cycle shows them.

For the boost, only what a change depends on must still be as shown: the
mode and the rooms. Otherwise the change is refused with a message that the
boost changed on the controller.

## Zones

Every zone that reports a heating mode and a room temperature gets a climate
entity. It stays available while the mode is valid; if the controller does
not use the room temperature at the moment, the current temperature is
unknown and the zone can still be controlled.

- `heat` is the manual mode, `auto` the schedule. Room controllers have no
  off mode. *Confirmed on a TC100.2.*
- In manual mode a new target changes the manual setpoint. *Confirmed on a
  TC100.2.*
- **Temporary setpoint.** In the schedule mode a new target sets a temporary
  setpoint. It lasts only until the next switch point of the schedule; the
  attribute `override_until_next_switch_point` says so. It must be at least
  the lowest manual setpoint of the zone. If the controller ends it at once,
  for example because a switch point was reached, a message of its own says
  so. *Confirmed on a TC100.2*; the case of a setpoint the controller ends at
  once is expected, untested. Like every room controller setting, the
  temporary setpoint follows the used and available flags: reported as not
  used, a change is refused unsent; reported as not available, the zone
  takes no target in the schedule mode. *Expected, untested:* the TC100.2
  sends no such flags for it, so whether a controller reports it as not used
  in the schedule mode is not known. If a temporary setpoint is refused with
  the message that the controller does not use it, I would be glad about a
  report with a diagnostics download.
- **Clear temporary setpoint.** A button per zone ends an active temporary
  setpoint while the zone follows its schedule. *Confirmed on a TC100.2.*
- **Advance next switch point** *(confirmed on a TC100.2)*. A button per zone
  that reports its next setpoint sets the temporary setpoint to that next
  setpoint, so the zone heats up or lowers its temperature now instead of at
  the next switch point. It lasts until that switch point. The button is
  available only while the zone follows its schedule and reports a next
  setpoint that the temporary setpoint can take (not "none", within its
  limits and steps, at least the lowest manual setpoint). The mode and the
  next setpoint are read again right before the change; if the next setpoint
  changed on the controller since the last reading, nothing is sent. The
  attribute `next_setpoint_advanced` (on the button, and on the zone climate
  while a temporary setpoint is active) is `true` while the temporary
  setpoint equals the next setpoint. The clear button ends it early.
- A mode together with a temperature changes the mode first and the target
  only after the controller has confirmed the mode. *Confirmed on a
  TC100.2.*
- **Locked zones:** while the away mode is active, a new target or clearing
  the temporary setpoint is refused with a message that names the away mode;
  the mode can still be changed. *The refused target is confirmed on a
  TC100.2; the rest is expected, untested.* A zone that the
  controller reports with a zone or communication error, or in standby,
  takes no change of its mode or its target at all; in standby its action
  is `off`. This also applies to the zone's own mode select and manual
  setpoint number. Nothing is sent in these cases. The attribute
  `control_lock` names the lock (`away`, `standby`, `unreachable`) and
  `away_mode` the state of the away mode.
- **Shown target** *(expected, untested):* the attribute `active_setpoint`
  is the setpoint the controller applies. While the zone is locked, has an
  open window or runs a boost, the target shown is this active setpoint;
  otherwise it is the manual or temporary setpoint just set. If a change
  stays unconfirmed, the zone keeps its target control and its limits until
  the value is read again within a minute; a further change waits for that
  reading.
- **Zone details:** sensors for the next setpoint, the minutes until it and
  the zone status (idle, heat request, zone error, communication error or
  warning, low battery); the climate entity's action follows the status
  (heat request heating, idle idle). With a low battery or a communication
  warning the zone goes on heating: since 0.9.3-beta.8 the action is heating
  while the valve is open or the active setpoint lies above the room
  temperature, otherwise idle, and without these readings the last action
  stays (before: unknown). The valve opening and the
  optimum start with its heat-up rate (disabled by default); a binary sensor
  "Window open". The window sensor follows the special function the zone
  list reports for the zone (`window_open`); only where the list does not
  say (an older controller, or another function such as a boost) it reads
  the zone's open window status, whose values `open` and `closed` are a
  guess. While the open window detection of a zone is switched off, the
  zone reports its window status as "not used". The zone list is read every
  five minutes for this. *The next
  setpoint, the zone status and the window sensor look right on a TC100.2;
  the other details are expected, untested.*
- **Open window detection:** a switch per zone and one for the system, and
  the system's open window duration and temperature where the controller
  allows writing them (the system's settings enabled by default since
  0.9.3-beta.8). A zone switch is refused while
  the controller does not offer the system's open window detection (not
  available). *Turning a zone's detection off and on is confirmed on a
  TC100.2; the system's settings are expected, untested.*

A room controller with zone climates gets no climate entity for its heating
circuit as well.

## Programs (heating schedules)

- **Program selection** *(confirmed on a TC100.2: switching a program and
  back, the select on every zone with the program names from the
  controller)*. A select per zone chooses the zone's program. Its options
  are the program numbers, so automations keep working when a program is
  renamed; the names are in the attributes `program_names` and
  `program_name`. Changing the program does not switch the zone to the
  schedule. The option `0` ("No schedule") detaches a zone from its heating
  schedule, like the app; a zone that already reports 0 shows this option
  instead of an unknown state *(expected, untested)*. A selection and a changed switch point are read back like every
  other change (1, 2, 4 and 8 seconds); if the controller has not confirmed
  them by then, the message says that the change was sent but is not
  confirmed yet. On a large system the program list is read together with the
  zones and searched again if it is missing.
- **Editing switch points** *(expected, untested)*. Under **Configure → Room
  controller schedules** you can change the time and temperature of an existing
  switch point of a week or day program, add switch points and delete one or
  several of them at once, down to an empty day, like the app; what the
  controller does on a day without switch points is not confirmed. A day can
  be copied to other days (the whole week is sent once). Heating schedules can
  be created, renamed, copied and deleted, like the app; deleting asks for
  confirmation and does not change the zones that use the schedule. This is
  offered where the controller reports the program names as writable. A
  change affects every zone that uses the program. If the editor shows a program read-only, the diagnostics name
  the reason per program (`rrc_programs.schedules` and
  `rrc_contract.schedule_issues`, see [diagnostics](diagnostics.md)).

## Away mode, absences and special days

- **Away mode** is a switch, the **away temperature** a number. *Turning the
  away mode on and off is confirmed on a TC100.2; the away temperature
  reading looks right, changing it is expected, untested.*
- **Absences and special days** *(creating and deleting a one-day absence
  confirmed on a TC100.2; everything else expected, untested)* appear as a
  calendar of whole days, in the controller's time zone. You can create,
  change and delete absences there. Special days that run like another
  weekday (for example a holiday run like Sunday) can be created and changed
  for room controllers, like the app, not only deleted (expected, untested):
  in the calendar such a day keeps its type when it is moved or renamed, and
  under **Configure → Room controller schedules → Special days** a special
  day is created or changed with its type (absence or "Like Monday" to "Like
  Sunday"; a new one starts as an absence, as in the app), shown before and
  after and sent once. A name has at most 32 bytes (fewer
  characters with umlauts or emoji), events may not overlap, not even on
  their first or last day, and the end may not be in the past. An overlap
  is shown in the form of the special day, where the days can be corrected;
  one found only when sending leads back to that form. Events lie
  between 2016 and 2099. Recurring events, descriptions and locations are
  not supported.
- If one event list cannot be read for a moment (the controller answers 500
  at times), its events stay in the calendar from the last valid reading as
  long as any reading stays valid (three poll intervals), so a running
  absence does not end in Home Assistant. The attribute `stale` is `true`
  meanwhile, and the calendar cannot be changed until every list reads
  again.
- An event list that the controller names but that got no answer at the
  start (for example a sporadic 500) does not stop the setup. It is not
  taken as missing: it is searched again after the start like other missing
  parts, and until it reads the calendar cannot be changed, because an event
  in it could overlap a new one. The same applies to a list that the
  discovery asked for without an answer; a controller without one of the
  three lists therefore shows its events but cannot change them.
- A change of the events is sent once. A new event is recognised by its
  name, dates and type, also if the controller gives it the number of an
  older event. A change only needs the lists it can show in; another list
  that cannot be read for a moment does not leave it unconfirmed. If the
  controller does not confirm it in time, the next change is refused for up
  to ten minutes until the first one shows, so an event is never created
  twice.

## Boost and fireplace function

*Turning the boost on and off is confirmed on a TC100.2, and the boost
settings readings look right; everything else is expected, untested.*

- **Boost:** a switch, the boost temperature and the boost duration. The
  switch writes the controller's boost settings as a whole: a start sends
  the temperature, the duration and the rooms together with "on", a stop the
  same with "off". The temperature and duration numbers send nothing by
  themselves: while the boost is off, a new value is kept (also across a
  restart), shown, and sent with the next start; while the boost runs, a
  change is refused with a message of its own. Turning it on while it runs
  sends nothing. *Expected, untested:* whether the controller would also
  take a new temperature or duration alone is not known, so it is never
  sent alone.
- **Rooms of a boost:** chosen on the controller. A start heats only the
  chosen rooms that still exist and that the controller allows for the
  boost; without such a room, or if the controller names no allowed rooms,
  the boost is refused. A boost in a form the integration does not know
  completely is shown but not changed.
- **Start room boost** (action `bosch_buderus_heating.start_room_boost`,
  since 0.9.3-beta.7, *expected, untested on a real installation*): starts
  the boost for rooms you choose, with an optional duration in hours and
  temperature in °C. The target is the boost switch, the rooms are the room
  climate entities of the same controller. Before sending, the boost, the
  zone list and the limits are read again in one request. A room the
  controller does not allow for the boost, a running boost (stop it first)
  and a value outside the limits are refused, and nothing is sent. The
  limits are the ones the controller reports; without them the action takes
  1 to 8 hours and 5 to 30 °C in steps of 0.5. Without a duration the boost
  runs 8 hours where the limits allow it, otherwise for the controller's
  duration; without a temperature it uses the controller's boost
  temperature. The boost is sent once as a whole and read back. If the
  controller refuses the rooms (HTTP 400), the message names them and the
  boost is read again with the next cycle. `validate_only: true` only
  checks and answers. The answer lists the rooms, the duration, the
  temperature and `confirmed`. The values kept by the boost numbers are
  not used by the action. Since 0.9.3-beta.8, with several boost switches,
  the rooms of every controller are checked first; a room of another
  controller stops the action before any boost starts. Example:

  ```yaml
  action: bosch_buderus_heating.start_room_boost
  target:
    entity_id: switch.room_controller_boost
  data:
    zones:
      - climate.bathroom
    duration: 2
    temperature: 23
  ```
- **Fireplace function:** a switch, enabled by default since 0.9.3-beta.8.

## Hot water

*Changing the mode (`ownprogram` → `high` → `ownprogram`) is confirmed on a
TC100.2, and the mode and temperature readings look right; everything else
is expected, untested.*

- The operating mode as a select and as a water heater entity. A controller
  that lists its modes offers exactly those. One that lists none offers
  off, comfort and own program; while it reports one of the eco levels
  (eco or eco+, the levels of a heat pump), it offers these two as well.
  If the controller reports its heat source as a heat pump alone
  (`/heatSources/type`), all five modes are always offered, so eco can be
  chosen again after comfort. Since 0.9.3-beta.7 a hybrid system counts like a
  boiler here: off, comfort and own program, plus the eco levels while the
  controller reports one. On these systems, after you switch away from an
  eco level, it is offered again only once the controller reports it. A controller that sends an empty list of modes
  keeps the mode as a reading only, so nothing is guessed; the diagnostics
  count such lists (`operation_mode_options_empty`). Both cases are expected,
  untested. If the controller reports the hot water mode as not available,
  there is no water heater entity.
- The hot water setpoint (`temperatureLevels/high`) as a number. Since
  0.9.3-beta.7 it is named **Hot water setpoint**, apart from the measured
  hot water temperature next to it; from 0.9.0 it was called "Hot water
  temperature", before that "Comfort start temperature", the name this level
  has on other gateways. Since 0.9.3-beta.8 its entity ID follows this name
  (`number.…_hot_water_setpoint`); an entity ID or a name you set yourself
  stays. It follows the
  step the controller reports; without one, since 0.9.3-beta.7 it takes 0.5 °C
  steps from its minimum (expected, untested). Above 60 °C a notice about
  the risk of scalding follows a confirmed change.
- **Extra hot water:** a switch and its duration in minutes. The switch does
  not turn on while the duration is 0; set the duration first. In
  **Operate appliance** the duration is written before the switch.
- **Thermal disinfection:** a switch, the weekday, the start time (in
  five-minute steps, unless the controller reports another step) and the
  result of the last run. Since 0.9.3-beta.7 the switch, the day and the start time
  are enabled by default for new installations, where the controller reports
  them as writable (a control reported as not writable is not created);
  entities you already have keep their state. Switching the disinfection off
  writes at once and then shows a persistent notice that it protects the hot
  water against Legionella; switching it on removes the notice. Without a
  list of days from the controller, "every day" is offered only on a heat
  pump alone, or while the controller reports it. Expected, untested.
- **Current hot water schedule level** (disabled by default): the level of
  the hot water program right now, calculated from its switch points and the
  controller's clock. It shows the levels as the program names them; with a
  boiler, eco and eco+ may mean off. The clock is read as
  `/gateway/DateTime` or, since 0.9.3-beta.7, as `/gateway/dateTime`,
  whichever the gateway reports.
- **Hot water at the appliance:** if the controller reports with the hot
  water mode that hot water is switched off or set to ECO at the appliance
  (a short state text: off, eco, intelli or comfort; another text shows as
  unknown), the water heater shows it in the attribute
  `appliance_hot_water_state`, and a diagnostic sensor (disabled by default)
  shows it as well. The sensor appears once the controller has reported such
  a state. It locks no mode. *Expected, untested.*

Each hot water entity follows the used and available flags of its own value.
Unlike the EasyControl and MyMode apps, the reported hot water system does not
hide the other hot water entities; no controller is known yet that reports
hot water values without having hot water.

## Heating circuit

*Expected, untested.*

- Summer/winter switching by outdoor temperature (off or automatic) with its
  heating limit, enabled by default since 0.9.3-beta.8, and night setback by
  outdoor temperature (off or automatic) with its threshold, disabled by
  default.
- The season mode, only when the controller offers at least two modes and
  reports its current mode among them, and the setpoint optimization. Both
  are everyday settings and enabled by default. The setpoint optimization is
  a switch for the values `on` and `off`; a controller that reports `true` or
  `false` instead shows the value without a switch.
- A sensor for the operating season (heating, cooling, idle).
- **Power demand** (in %) and **Supply temperature setpoint** (in °C) of the
  circuit, enabled by default, and the **Design outdoor temperature** (in
  °C) as a diagnostic sensor, disabled by default. Before 0.9.3-beta.7 these
  were disabled diagnostic sensors with technical names; they keep their
  entity IDs, and on the update the first two are enabled unless you
  disabled them yourself. A value in another unit is not shown (no
  conversion). They are readings only.
- **For specialists, disabled by default:** the heating curve (base and end
  point), the minimum and maximum supply temperature and the room influence.
  Enable them only if you know these settings. The base point and the
  minimum supply temperature stay at or below the end point and the maximum
  supply temperature; before a change these limits are read again, and
  nothing is sent if one of them changed. In **Operate appliance** several
  limits can be changed in one step: the order of the writes keeps them in
  order, and a step that would break it sends nothing.
- The heating curve, the supply limits, the room influence and the
  summer/winter and night settings only act with weather-compensated
  control. While the circuit uses another control (control strategy other
  than `weather`), a change is refused with a message, and **Operate
  appliance** does not show these settings.
- **Control strategy** (since 0.9.3-beta.7, *expected, untested on a real
  installation*): a selection between weather-compensated and
  room-controlled control, a configuration entity disabled by default. It
  exists only while the controller reports the leaf as writable and its
  current value is one of the two; a circuit without a choice (`none`)
  keeps the reading. **It changes how the heating circuit is controlled**:
  change it only if you know what your system needs. A change reads the
  value again, is sent once and read back; after a change to
  weather-compensated control the heating curve and the other settings
  above accept changes again without a restart.
- **Cooling humidity synchronisation** (since 0.9.3-beta.7, *expected,
  untested on a real installation*): a switch over the strings
  `true`/`false`, a configuration entity enabled by default since
  0.9.3-beta.8, only on a controller with cooling that lists the leaf as writable. A controller that
  does not list it is never asked for it.
- Installer settings (heating system type, room control type) are never
  written. Changing the heating system type resets the heating curve
  settings to their defaults, as the EasyControl and MyMode apps warn; change
  it there.
- The heat-up speed is switched off by the manufacturer and is never
  written; it is at most a disabled reading.
- A setting that the controller reports but that gets no control, for
  example because it is not writable, has a single season mode or reports
  no limits, is shown by its read-only sensor: from 0.9.0 a diagnostic
  sensor enabled by default. While the control exists, the sensor stays a
  disabled duplicate. This applies only to entities created from 0.9.0; an
  existing sensor keeps its setting, and you can enable it under
  **Settings → Devices & services → Entities**. The same holds for the
  temperature of the open window detection of the system.

## System, faults and maintenance

*The display and cause code, the system pressure and the humidity look right
on a TC100.2; everything else is expected, untested.*

- Sensors for the display code, the cause code, the system pressure (only
  with the unit bar) and its status, and the indoor humidity. The
  maintenance request text, the controller's air, chip and board
  temperatures and the firmware update state are disabled by default. The
  indoor humidity is shown as a value in %. A comfort rating (too dry,
  comfortable, too humid) like in the EasyControl and MyMode apps is not
  offered; the humidity and the room temperature are both available for your
  own templates.
- **Module versions** (since 0.9.3-beta.7): the firmware version and build of the
  Wi-Fi module and the operating system and application version of the
  HomematicIP module, as diagnostic sensors disabled by default; read once,
  also when the controller does not list them. The network name, addresses
  and the MAC address stay excluded. *Expected, untested.*
- **Controller temperature offset** (since 0.9.3-beta.7, *expected,
  untested on a real installation*): a number for the controller's own
  temperature offset, a configuration entity disabled by default, only
  while the controller reports it as writable with limits in °C or K. A
  value outside the limits or off the step the controller reports is
  refused without sending; a change is read back. The offset is a
  temperature difference. The former reading keeps its entity ID and stays
  a disabled diagnostic sensor. The offset of a radio device (see below) is
  a separate setting with its own name.
- Binary sensors **Locking fault** (the appliance is locked out until a
  manual reset), **Blocking fault** (clears on its own), **Maintenance due**
  and **Refill needed**. Since 0.9.3-beta.7 the refill flag is read once per
  discovery also when the controller does not list it; a controller without
  it answers HTTP 500 and gets no sensor. *Expected, untested.*
- **Heating operation**, **Hot water preparation** and **Electric heater**
  (binary sensors, enabled by default), derived from the controller's
  status icons (`/gateway/ui/icons`): heating and hot water are on or off
  only when an icon says so, otherwise unknown; the electric heater is off
  in every valid list without its icon. The heating sensor lists the known
  icons in its attribute `icons`; an unknown icon is only counted in the
  diagnostics. The icons are read with the live values. *Expected,
  untested.*
- **For diagnostics, disabled by default** (*expected, untested*):
  - **Heat generator connection**: EMS, OpenTherm, IRTS, on/off or heat
    interface unit, from the component list of the controller (only the
    component type is read, no serial number or version). Without a
    component list it shows EMS; while the list is not read, the sensor is
    unavailable. The attribute `appliance` names the appliance: no
    appliance, heat pump or EMS, or the connection.
  - **Bus connection** (wired, wireless or none; another text as it is).
  - On a system whose heat source type is exactly `Hybrid`: **Compressor
    status (hybrid)** (another status shows as it is, never as OK),
    **Maximum supply temperature (hybrid)** (only in °C) and **Smart grid
    mode** (blocked, normal, preferred, forced; another number shows as
    unknown). Other systems never read these values.
  - **Heat generator connected**: a binary sensor only; it is never offered
    as a switch.
- **Fault texts:** radio device faults get their own texts (lost
  connection, low battery, valve adaptation pending, valve too stiff, valve
  travel too large or too small, valve in a wrong position), other radio
  device faults the text "Radio device fault (code …)". Cause codes for a
  too low water pressure read "Water pressure too low".
- **Fault times:** a time the controller sends without a time zone is read
  as local time in Home Assistant's time zone, as the controller shows it;
  a time with a zone keeps it. *Expected, untested.*
- **Maintenance messages:** a notification with the numeric class 18 or 20
  counts as maintenance on every gateway, not as a fault. Under **Configure →
  Notifications** an option, off by default, also shows warnings and
  maintenance in the bell notification. See [faults](faults.md).
- **Display levels:** a notification that the controller marks for experts
  or installers (display level 0, 2 or 4, numeric class below 18) stays
  listed under Active notifications, but does not turn on System fault and
  does not show in the bell. See
  [display levels on room controllers](faults.md#display-levels-on-room-controllers).

## Further settings and readings

*Expected, untested on a real plant: the leaf names and JSON types were seen
on a TC100.2, nothing was switched or compared against the app.*

- **Automatic absence** and **Notification light** are switches over the
  strings `true`/`false`, enabled by default since 0.9.3-beta.8. They exist only while the
  controller offers the leaf as writable with these two values; a plant that
  reports another format gets no switch. The list of users of the automatic
  absence is never read.
- Binary sensor **Coming home expected** (the controller's coming-home flag)
  and sensor **Coming home prediction** (the controller's value in minutes,
  disabled by default).
- **Presence sensor setting** (the controller's text value, disabled by
  default, diagnostic): writable on the controller but shown as a reading
  only.
- **Hydraulic balancing** (since 0.9.3-beta.7, *expected, untested on a
  real installation*): a switch over the strings `true`/`false`, a
  configuration entity disabled by default, only while the controller
  reports the leaf as writable with one of these values. **It acts on every
  valve of the system**, and a wrong setting may only show much later; there
  is no extra confirmation step. A change reads the value
  again, is sent once and read back. The binary sensor **Hydraulic
  balancing** (disabled by default, diagnostic) stays as it was.
- **Readings of `true`/`false`** (since 0.9.3-beta.7): the reading of
  every setting the controller reports with the strings `true`/`false`
  shows on or off, as a switch does: child lock, repeater function, away
  mode, fireplace function, automatic absence, notification light,
  hydraulic balancing and cooling humidity synchronisation, and the
  read-only whisper mode and valve calibration. Up to 0.9.3-beta.6 the
  child lock, the away mode and the whisper mode showed the raw value;
  automations that compare them with `true` or `false` need `on` or
  `off`.
- **Total solar yield** per solar circuit (kWh, total increasing, only with
  the unit kWh) and **Hot water system** per hot water circuit (the
  controller's text, disabled by default, diagnostic).
- A leaf the controller does not list, reports unavailable or reports in
  another shape gets no entity. The writes follow the usual rules: one
  request, read back, no retry.

## Energy history

*Expected, untested.* The unit kWh is assumed but not confirmed on a real
controller.

The controller's daily energy history is imported into the Home Assistant
statistics, not as entities. The names end with "(kWh expected)" to show
that the unit is not confirmed. They cover the electricity and heat of the
heat pump, the boiler and the electric heater for heating and hot water, the
cooling of the heat pump, the solar electricity produced, gas for heating
and hot water and the daily mean outdoor temperature.

- **Gas is always imported in kWh** ("Gas heating (kWh expected)"),
  whatever gas unit is selected on the controller (kWh, m³, litres or
  MBtu). The history itself carries no unit; the controller only converts
  the values for its own display. This is a deliberate exception to the
  rule of never guessing a unit elsewhere in the integration. The
  diagnostics show the selected gas unit as `gas_unit`. If your gas values
  look wrong, please report them on GitHub with the diagnostics and the
  value your controller or app shows for the same day.
- Choose the statistics yourself in the **Energy** dashboard; nothing is
  added there automatically.
- The EcoDesign export of the EasyControl and MyMode apps is not offered;
  the energy history is already in the Home Assistant statistics.
- Only completed days are imported. A first import reads every day the
  controller keeps, page by page from its oldest day, with the same limit
  of eight requests per run; a long history can take more than a day.
  Changed days are recalculated up to 31 days back.
- **Reading the whole history again once:** after the update to
  0.9.3-beta.7 an existing import reads the whole history once more, next to
  the import of new days and within the same request limit. When it has
  reached the running day, all sums of the statistics are written anew in
  one go: this adds days older than the previous 400-day limit and the gas
  values that were left out before. The statistic IDs stay the same; each
  sum continues from the recorded row before the controller's oldest day,
  so it never runs backwards. Until then the recorded statistics stay as
  they are.
- **Correction factor for boiler values:** where the controller reports a
  correction factor (`/energy/offset`, in percent), the boiler heat and the
  gas for heating and hot water are multiplied by it; heat pump, solar and
  boiler electricity values stay unchanged. No value or 0 counts as 100 %;
  a negative factor or one outside the reported limits is not applied
  (`offset_invalid` in the diagnostics). When the applied factor changes,
  the whole history is read again and all sums are written anew with the
  new factor, also for the days before the change. The values may then
  differ from the controller's own export, which stays uncorrected.
- **Hourly values:** controllers from firmware 5.3.0 that keep hourly values
  for the last days get completed days written hour by hour into the same
  statistics. A day is only taken hour by hour when its hours add up to its
  daily value (within 0.05 kWh); otherwise it stays one daily row. Daily
  and monthly totals stay the same. When the whole history is read again
  (once after the update, and after a new correction factor), days older
  than 31 days are written as one daily row each, so their hourly values
  are no longer shown. If the controller refuses the hourly
  values (HTTP 400 or 404), they are not asked again until its firmware
  changes. When the requests of a run end between two pages of hourly
  values, the next run goes on at the page of the unfinished day (since
  0.9.3-beta.8; before, every run started again at the first page, so days on
  later pages never got their hours); after the last page the next run
  starts at the first page again.
- **Costs (calculated):** for the electricity and gas values a cost
  statistic is imported next to each value, named "… cost (calculated)",
  using the prices stored in the controller: on a hybrid system the energy
  tariffs (oil or gas by the heat source type), otherwise the electricity
  and gas prices of the energy view. The currency is the one set on the
  controller, otherwise the one of Home Assistant. A day is priced when it
  is imported, so a price change applies from the next new day on; a first
  import prices all days with the current price. When the whole history is
  read again (once after the update to 0.9.3-beta.7, and after a new
  correction factor), the days of the last 31 days keep their price; older
  days are priced with the current price, so their recorded costs can
  change. If the gas unit has never been read, the controller answers it
  with a server error and the gas price of the energy view depends on it,
  the import waits for it (at most a day) so that no day is stored without
  its gas cost; without such a price (no gas price, or the per-kWh gas
  tariff of a hybrid system) nothing waits. Since 0.9.3-beta.8 nothing waits
  either on a controller whose heat source type is a heat pump alone: it
  burns no gas even if the controller reports a gas price. After the update to
  0.9.3-beta.7 the first run reads the gas unit again before it prices
  anything, unless the previous version had already read kWh. The gas price of the
  energy view is per unit of the selected gas unit, so the kWh are
  converted first (natural gas or LPG per m³, MBtu, litres); the gas
  tariff of a hybrid system is a price per kWh and is used as it is. For litres the kWh are converted to litres
  before the price is applied; the controller's own view multiplies the
  kWh directly by the litre price, which comes out about ten times higher.
  An oil hybrid is always priced per litre. Without a valid price there is
  no cost statistic. Whether the **Energy** dashboard lets you choose such
  an external cost statistic depends on Home Assistant.
- **Environmental energy (calculated):** the heat of the heat pump less its
  electricity, for heating, hot water, cooling and in total
  ("Environmental energy … (calculated, kWh expected)"). Cooling is
  included, and a day on which the electricity exceeds the heat counts
  negative, so these sums can go down.
- Every run reads again from the last day already read, so a day that was
  still running when it was read is completed later. Controllers from
  firmware 5.3.0 are asked by date (the first time without a date), older
  ones by entry number. A controller that refuses both forms is asked again
  a week later, in the form that suits its firmware. A day without a record,
  a full history that drops its oldest day and a history that starts again
  do not stop the import.
- Older firmware reports two values under other keys (`eCH`, `eHW`). On a
  heat pump or hybrid system they count as the heat pump's electricity; on
  a boiler, without a heat source or with an unknown heat source type they
  count as gas (in kWh, like the other gas values). The heat source type is
  read once, only when such keys appear; until it is known, these days wait
  on the controller. If the controller answers its type with a server
  error, the days wait and every run reads the type again, for up to 24
  hours from the first error; the waiting also continues across a restart.
  Only then are the days imported without these two values, nothing is
  assumed, and the next run still reads the type again. A refused type (for
  example HTTP 404) counts as an unknown type at once.
- If the import starts over, for example after the integration was added
  again or its stored import state could not be read, the statistics
  continue from their last recorded value, so a sum never runs backwards;
  the history is then read once more and written anew as described above.
- The first import runs 15 minutes after the start, then every three hours,
  with at most eight requests per run, hourly values and the second reading
  included. The shared transport may repeat one of them once after a server
  error or a timeout.
- To remove the statistics, delete them under **Developer tools →
  Statistics**.
- The statistic IDs (`bosch_buderus_heating:rrc_<token>_<value>`) and the
  name of the stored import state contain a token of the gateway, never its
  identifier. The token is an HMAC-SHA256 of the gateway ID keyed with the
  instance ID of your Home Assistant, so the ID cannot be found back from the
  database or an export alone. It stays the same when the integration is
  added again and after a restored backup; on another installation the same
  gateway gets other statistic IDs.

Expected, untested: whether the history lists the running day, whether a
query by date answers from that day on or only for a day with a record,
what the first answer without a date contains, which heat source types
report the older keys, the shape of the hourly values, the correction
factor and the prices. The import is built to lose no day in each of these
cases.

## Energy settings

*Expected, untested on a real installation.* Where the controller reports
them, I read the settings of its energy view: the discovery probes them at
its end (twelve probes at most; a path answered with a server error counts
as missing), and they are refreshed with the slow readings. The history paths (`/energy/history…`,
`/energy/export…`) are never read by the discovery, only by the import.

| Path | Entity | Default |
| --- | --- | --- |
| `/energy/electricity/dayAverage` | Sensor "Electricity last 24 h" (energy, unit as reported, else kWh) | disabled |
| `/energy/electricity/monthAverage` | Sensor "Electricity daily average 30 days" | disabled |
| `/energy/offset` | Diagnostic sensor "Boiler values correction factor" (%) | disabled |
| `/energy/gas/unit`, `/energy/gas/type` | Select "Gas display unit" (m³, MBtu, kWh, L), "Gas type" (natural gas, LPG) | disabled |
| `/energy/currency` | Select "Currency" (shown decoded; only values the controller lists), otherwise a sensor | disabled |
| `/energy/electricity/price`, `/energy/gas/price` | Number "Electricity price", "Fuel price" | disabled |
| `/energy/{electricity,gas,oil}/annualGoal` | Number "Annual goal electricity/gas/oil" | disabled |
| `/system/energyTariff/night/electricity/…` | Switch "Night tariff", number "Night tariff price", time "Night tariff start/end" | disabled |

- Which device the two electricity sensors measure is not known; they get
  no entity when the controller marks them as not available or not used.
- A setting becomes a control only when the controller reports it as
  writable (with its list of values or its limits); otherwise it is a
  disabled read-only sensor. The night tariff switch needs exactly two
  listed values, its start and end need whole minutes after midnight. Each
  change reads the value again first, is sent once and read back, without a
  retry.
- The gas unit only changes how the controller displays gas and how the
  costs are converted; the history is imported in kWh in any case.
- The night tariff is probed only where `/system` lists `energyTariff`
  (hybrid systems). On a hybrid system it may affect which energy the
  controller prefers for its costs.

## Radio devices

Every radio device in the controller's device list becomes its own device
below the controller, with its zone as the suggested area. Since
0.9.3-beta.8 a new device takes the name its list entry carries (the name
given in the app, sent in Base64 like the zone names); without one it is
named after its type and list ID (for example "Radiator thermostat 2"), as
before. A device created before keeps its name and entity IDs. *On a TC100.2 the
eight radiator thermostats appear as separate devices in the right areas,
and their battery and valve state look right.*

- **Read** *(otherwise expected, untested):* "Battery low" (enabled),
  "Radio signal" (disabled by default) and the firmware version; for
  radiator thermostats also the valve opening, the maximum valve opening,
  the temperature at the valve, the valve state and the whisper mode (quiet
  valve motor operation), all disabled by default, and a binary sensor
  "Valve problem" (enabled). It is on while the valve reports that it is too
  tight, that its adjustment range is too big or too small, that it is in an
  error position, or that its adaption waits (for example because the
  thermostat is not mounted correctly); its attribute `valve_problems` names
  the states.
- **Settings** *(expected, untested):* the child lock (enabled by default
  since 0.9.3-beta.8), the temperature offset (only while the device uses
  it) and the sensitivity of the open window detection (high, medium, low),
  both disabled by default. Where the
  child lock is not writable, there is no switch; its reading shows the
  child lock as on or off (a diagnostic entity, enabled; up to 0.9.3-beta.6
  the raw value `true`/`false`). The
  sensitivity offers only the levels that lie within the limits and on the
  step the device reports; with limits that leave fewer than two levels
  there is no selection, and the diagnostics count it as
  `window_sensitivity_too_few_options`. A level read from the device that
  its limits do not offer (set elsewhere) is listed too, so the selection
  shows it, but only an offered level is sent. The real limits are not
  confirmed yet. The offset and the sensitivity are temperature differences: limits in
  °C, in K or without a unit count alike, within ±10 K; a device that
  reports them in °F gets no control.
- **Calibrate valve** (since 0.9.3-beta.7, *expected, untested on a real
  installation*): a button for each radiator thermostat whose calibration
  leaf the controller reports as writable, a configuration entity disabled
  by default. **The valve moves through its whole range**; calibration can
  take up to a minute. A press reads the valve status first, sends the
  calibration once and then reads the valve status every 10 seconds for up
  to one minute. The attribute `calibration_result` shows `running`
  while the status is read, then `confirmed` (the valve reported a running
  or newly finished adaption), `problem` (the valve reported a problem
  state) or `sent_not_confirmed` (no such state within the minute),
  `calibration_finished_at` the time. A second press before the first one
  is sent or while the status is still read is refused without sending.
- **Repeater function** (since 0.9.3-beta.7, *expected, untested on a real
  installation*): a switch for a plug-in repeater whose repeater leaf the
  controller reports as writable with the strings `true`/`false`, a
  configuration entity disabled by default. Where the leaf is not writable,
  there is no switch; its reading shows the repeater function as on or off
  (a diagnostic entity, enabled). Other device types are never
  asked for it; the diagnostics count the device types and the form of the
  leaf, without identifiers.
- **Never written:** the whisper mode. Radio devices are paired and removed
  on the controller or in the EasyControl or MyMode app: pairing needs the
  device's radio key, which the integration never reads.

The device settings are read every 15 minutes.

## Requests to the cloud

The integration keeps the load on the cloud bounded:

- **Discovery** reads at most 512 paths, in batches of at most 30 and at
  most eight levels deep. On a room controller the zone, program and device
  lists are read first. The setting leaves of the radio devices have a cap of
  their own of 192 paths outside the 512: the first leaf of every device
  comes first, then the second, so the cap drops the least important leaves
  of all devices instead of whole devices.
- **HTTP 5xx rule.** These controllers answer HTTP 500 for a path they do
  not have. Such an answer to a catalog or optional probe counts as
  "missing" and does not count towards the three 5xx answers in a row that
  end the discovery. For optional probes and zone detail leaves, an item
  answered with 5xx in a batch is not read again on its own. Roots,
  advertised references and a failing request as a whole keep the outage
  rule. The rule applies only while the cloud answers: a batch of nothing
  but such probes (for example the radio device settings) carries one path
  read before; if neither that path nor any other answers, the 5xx answers
  count as an outage, not as missing parts. A 5xx
  answer below `/events` or `/energy` never ends the discovery. An event
  list the controller names is not taken as missing after a 5xx answer; it
  is searched again after the start.
- **Service values:** the refill flag, whether the heat generator is
  connected, the status icons and the bus connection are read once per
  discovery even when the controller does not list them, and the hybrid
  values once the heat source type reads `Hybrid`. A controller without
  them answers HTTP 500, which counts as missing (the rule above); the
  next discovery asks again.
- **Never read:** the radio key and radio identifier of each device, user,
  installer, password, location and phone data, and the single event
  entries (`/events/evN`, `/events/activeEvent`): the event lists hold the
  events, and the entries are only written. An inventory stored by an
  earlier test version drops them.
- **Energy history:** at most eight requests every three hours.

On the large synthetic test controller with all functions active, the setup
needs 23 batch and 8 single requests, and one hour of regular polling about
150 requests (152 measured). The zone list read every five minutes joins
batches that are sent anyway: it adds about 11 path reads per hour but no
request. See [request behavior](request-behavior.md) for the general
rules.

## A short cloud blip

A refresh that fails without an answer (no connection, timeout, server error,
request limit) no longer turns the room controller entities `unavailable` for a
minute. The boost switch and its numbers, the operating season, the hot-water
sensors and the disinfection time, the window sensitivity and valve problems of
the radio devices, the heating program selection and the event calendar keep
their last values while at most three refreshes in a row failed and the outage
began less than five minutes ago, like the generic controls and every other
cloud family. The zones, the radio device values, the system entities and the
climate entities already stayed shown within the validity of their readings
and keep doing so. During that time a change is refused with the message that the
cloud is not reachable, and nothing is sent; a change always reads the setting
again first. A rejected sign-in, a stopped source, an unexpected error and an
explicit answer such as 403 or 404 are never held. See
[a short cloud blip](reading-validity.md#a-short-cloud-blip). Expected, not yet
observed on a real controller.

## Sign-in, local access and older firmware

Sign in with the SingleKey ID of the app in which the controller is set up,
and choose the brand of that app in the setup. Whether this sign-in reads a
CT200 is still to be confirmed; if not, the diagnostics show
`access_reason: scope_or_permission_denied`.

There is **no local access** for these room controllers. A room controller
with older firmware does not appear in the account's device list until its
firmware has been updated and it has been set up in the current app with the
SingleKey ID.

If the cloud answers the product type of a room controller
(`/gateway/productType`) with HTTP 400 while its other data arrive, it reports
the device as not supported. **Settings → System → Repairs** then shows "The
cloud reports this room controller as not supported", the log has one
warning, and the diagnostics show `product_type_status: 400` under
`cloud_data_access`. The notice ends as soon as the cloud reports the product
type, or with a reload of the integration. A 400 without any other answer of
the gateway stays an ordinary failed request. Expected, not yet observed on a
real controller.

<!-- site:de -->

## Deutsch

Raumregler der Plattform RRC 2.0 wie TC100.2 und CT200 sind nur über die
Cloud angebunden; einen lokalen Zugang gibt es nicht. Ich erkenne sie an
ihren Ressourcen, nie an einem Modellnamen.

**Bestätigt** ist an einem TC100.2 bisher:

- mit 0.9.0-alpha.4: das Lesen der Zonen (Raumtemperatur, aktiver Sollwert,
  Zonennamen), das Umschalten zwischen manuellem Betrieb und Zeitprogramm
  (`userMode` `manual`/`clock`) und das Ändern des manuellen Sollwerts;
- mit 0.9.0-alpha.5 (Reglerfirmware 05.04.00, fünf Zonen), jeweils in der
  App des Herstellers geprüft und danach zurückgestellt: Programm wechseln
  und zurück; vorübergehender Sollwert im Zeitprogramm samt Aufheben-Taste
  (Home Assistant zeigte das neue Ziel nach etwa einer Minute); Klima auf
  `heat` mit Ziel und zurück auf `auto` (erst die Betriebsart, dann das
  Ziel); Fenster-offen-Erkennung einer Zone aus und ein; eintägige
  Abwesenheit im Kalender anlegen und löschen; Warmwasser-Betriebsart
  `ownprogram` → `high` → `ownprogram`; Boost ein und aus; Abwesenheit ein
  und aus, dabei wurde ein neues Zonenziel mit der Meldung zur aktiven
  Abwesenheit abgelehnt;
- ebenfalls mit 0.9.0-alpha.5: Die Discovery läuft vollständig durch, und
  jede Zone bekommt ihre Programmauswahl mit den Programmnamen des Reglers;
- Messwerte, die stimmig aussehen: Klima je Zone mit nächstem Sollwert und
  Zonenstatus, Fenstersensoren, Anlagendruck, Außentemperatur,
  Luftfeuchte, Anzeige- und Ursachencode, Boost-Einstellungen,
  Abwesenheitstemperatur, Warmwasser-Betriebsart und -Temperatur; die acht
  Heizkörperthermostate erscheinen als eigene Geräte in den richtigen
  Bereichen, mit Batterie- und Ventilzustand.

Die Funktionen im Überblick; **was oben nicht als bestätigt genannt ist,
ist erwartet, ungetestet**, ebenso der CT200 insgesamt:

- **Zonen:** vorübergehender Sollwert bis zum nächsten Schaltpunkt mit
  Aufheben-Taste, nächster Sollwert, Minuten bis dahin, Zonenstatus (bei
  schwacher Batterie oder Kommunikationswarnung heizt die Zone weiter: seit
  0.9.3-beta.8 zeigt die Klima-Aktion „heizen“, solange das Ventil offen ist
  oder der aktive Sollwert über der Raumtemperatur liegt, sonst „Leerlauf“,
  ohne diese Werte die letzte Aktion),
  Ventilöffnung, optimierter Start, Fenster offen (aus der Sonderfunktion
  der Zonenliste, sonst aus dem Fensterstatus der Zone; solange die
  Fenster-offen-Erkennung einer Zone ausgeschaltet ist, meldet die Zone
  ihren Fensterstatus als „nicht verwendet“),
  Fenster-offen-Erkennung (die Einstellungen des Systems seit 0.9.3-beta.8
  standardmäßig aktiviert; der Zonenschalter nur, solange der Regler die
  Erkennung des Systems anbietet). Die Taste **Nächsten Schaltpunkt
  vorziehen** setzt den vorübergehenden Sollwert auf den nächsten Sollwert,
  nur im Zeitprogramm und nur mit einem nächsten Sollwert, den der
  vorübergehende Sollwert annehmen kann; das Attribut
  `next_setpoint_advanced` zeigt das an. Nach einer bestätigten Änderung
  einer Zone lese ich aktiven Sollwert, Zonenstatus, nächsten Sollwert, die
  Minuten bis dahin und die Zonenliste etwa fünf Sekunden später einmal
  nach, mehrere Änderungen hintereinander teilen sich diese eine Lesung.
  Auch der vorübergehende Sollwert folgt den Kennzeichen „genutzt“ und
  „verfügbar“; ob ein Regler ihn im Zeitprogramm als nicht genutzt meldet,
  ist offen (der TC100.2 sendet dafür keine Kennzeichen). Bei aktiver
  Abwesenheit lehne ich einen
  neuen Sollwert und das Aufheben ab, die Betriebsart bleibt änderbar; eine
  Zone mit Zonen- oder Kommunikationsfehler oder im Standby nimmt keine
  Änderung an. Das Attribut `control_lock` nennt die Sperre,
  `active_setpoint` den Sollwert, den der Regler anwendet; bei Sperre,
  offenem Fenster oder Boost zeigt die Zone ihn als Ziel. Ohne nutzbare
  Raumtemperatur bleibt die Zone bedienbar.
- **Zeitprogramme:** Programmauswahl je Zone; die Option `0` („Kein
  Programm“) löst eine Zone von ihrem Heizprogramm, und eine Zone, die schon 0
  meldet, zeigt diese Option statt eines unbekannten Zustands (erwartet,
  ungetestet). Unter **Konfigurieren → Zeitprogramme Raumregler** lassen sich
  Schaltpunkte ändern, hinzufügen und auch mehrere auf einmal löschen, bis zum
  leeren Tag; was der Regler an einem Tag ohne Schaltpunkte macht, ist nicht
  bestätigt. Ein Tag lässt sich auf andere Tage kopieren (die ganze Woche wird
  einmal gesendet). Heizprogramme lassen sich anlegen, umbenennen, kopieren und
  löschen, wo der Regler die Programmnamen als beschreibbar meldet; Löschen
  fragt nach und ändert die Zonen nicht, die das Programm nutzen. Eine
  Änderung betrifft alle Zonen mit diesem Programm. Details:
  [RRC-Zonen und Zeitprogramme](rrc-zones-and-schedules.md#deutsch).
- **Abwesenheit:** Schalter und Abwesenheitstemperatur; Kalender
  „Abwesenheiten und Sondertage“ mit ganzen Tagen zwischen 2016 und 2099,
  Abwesenheiten anlegen, ändern und löschen; Sondertage, die wie ein anderer
  Wochentag laufen (etwa ein Feiertag wie Sonntag), lassen sich seit
  0.9.3-beta.7 auch anlegen und ändern (im Kalender behält ein solcher Tag
  beim Verschieben oder Umbenennen seine Art; unter **Konfigurieren →
  Zeitprogramme Raumregler → Sondertage** mit ihrer Art anlegen oder ändern,
  ein neuer beginnt als Abwesenheit; eine Überschneidung zeigt schon das
  Formular des Sondertags, wo sich die Tage korrigieren lassen; erwartet,
  ungetestet);
  ist eine Terminliste kurz nicht lesbar, bleiben ihre Termine aus der
  letzten gültigen Lesung sichtbar (Attribut `stale`), geändert wird dann
  nichts; Boost (Schalter, Temperatur, Dauer; Räume am Regler): Temperatur
  und Dauer gehen nur zusammen mit dem Start hinaus, bei ausgeschaltetem
  Boost merke ich sie als Vorgabe für den nächsten Start, bei laufendem
  Boost wird eine Änderung abgelehnt; ein Start heizt nur Räume, die es noch
  gibt und die der Regler für den Boost erlaubt; Kaminfunktion (seit
  0.9.3-beta.8 standardmäßig aktiviert). Die Aktion
  **Raum-Boost starten** (`bosch_buderus_heating.start_room_boost`, seit
  0.9.3-beta.7, erwartet, an keiner echten Anlage getestet) startet den
  Boost für gewählte Räume, optional mit Dauer und Temperatur: Räume, die
  der Regler für den Boost nicht zulässt, ein laufender Boost und Werte
  außerhalb der Grenzen werden ohne Senden abgelehnt; ohne gemeldete
  Grenzen gelten 1 bis 8 Stunden und 5 bis 30 °C in Schritten von 0,5; ohne
  Dauer läuft der Boost 8 Stunden, wenn die Grenzen das zulassen, sonst mit
  der Dauer des Reglers; einmal gesendet und zurückgelesen. Seit
  0.9.3-beta.8 werden bei mehreren Boost-Schaltern zuerst die Räume jedes
  Reglers geprüft; ein Raum eines anderen Reglers beendet die Aktion, bevor
  ein Boost startet.
- **Warmwasser:** Betriebsart, Warmwasser-Sollwert (seit 0.9.3-beta.7 so
  benannt, getrennt von der gemessenen Warmwassertemperatur daneben; ab 0.9.0
  „Warmwassertemperatur“, vorher „Komfort-Starttemperatur“; die Entitäts-ID
  bleibt), Extra-Warmwasser mit
  Dauer, thermische Desinfektion (Startzeit in 5-Minuten-Schritten; seit
  0.9.3 Schalter, Tag und Startzeit bei Neuinstallation standardmäßig aktiv,
  wo der Regler sie als beschreibbar meldet; Ausschalten zeigt danach einen
  dauerhaften Hinweis zum Schutz vor Legionellen, Einschalten entfernt ihn;
  „täglich“ ohne Tagesliste des Reglers nur bei einer reinen Wärmepumpe oder
  solange der Regler es meldet; erwartet, ungetestet),
  aktuelle Programmstufe (nach der Uhr des Reglers, `/gateway/DateTime` oder
  seit 0.9.3-beta.7 auch `/gateway/dateTime`); meldet der Regler mit der Betriebsart, dass
  Warmwasser am Gerät ausgeschaltet oder auf ECO steht (aus, eco, intelli,
  comfort, sonst unbekannt), zeigt das der Warmwasserbereiter im Attribut
  `appliance_hot_water_state` und ein Diagnosesensor „Warmwasser am Gerät“
  (standardmäßig deaktiviert; erwartet, ungetestet). Ohne angebotene Liste
  biete ich Aus, Komfort und
  Eigenes Programm an, solange der Regler Eco oder Eco+ meldet auch diese
  beiden; meldet der Regler als Wärmeerzeuger eine reine Wärmepumpe, immer
  alle fünf, sodass Eco nach Komfort wieder wählbar ist (seit 0.9.3-beta.7 zählt
  ein Hybridsystem hier wie ein Kessel); eine leere Liste lässt die
  Betriebsart nur lesbar. Extra-Warmwasser schaltet nicht mit der Dauer 0
  ein. Meldet der Regler für den Warmwasser-Sollwert keine Schrittweite,
  gilt seit 0.9.3-beta.7 0,5 °C ab dem Minimum (erwartet, ungetestet); über
  60 °C folgt einer bestätigten Änderung ein Hinweis zur Verbrühungsgefahr.
  Jede Warmwasser-Entität folgt den Kennzeichen „genutzt“ und „verfügbar“
  ihres eigenen Werts. Anders als in EasyControl und MyMode blendet das
  gemeldete Warmwassersystem die übrigen Warmwasser-Entitäten nicht aus; ein
  Regler, der Warmwasserwerte meldet, ohne Warmwasser zu haben, ist nicht
  bekannt.
- **Heizkreis:** Sommer-/Winterumschaltung mit ihrer Heizgrenze (seit
  0.9.3-beta.8 standardmäßig aktiviert) und Nachtabsenkung mit ihrer
  Schwelle (standardmäßig deaktiviert), Saisonbetrieb (nur mit mindestens
  zwei angebotenen Betriebsarten und wenn die aktuelle darunter ist) und
  Sollwertoptimierung als alltägliche Einstellungen standardmäßig aktiviert,
  Betriebssaison; „Leistungsanforderung“ (%) und „Vorlauf-Sollwert“ (°C)
  standardmäßig aktiviert, „Auslegungs-Außentemperatur“ (°C) als
  deaktivierter Diagnosesensor; vor 0.9.3-beta.7 waren das deaktivierte
  Diagnosesensoren mit technischem Namen, die Entitäts-IDs bleiben, beim
  Update werden die ersten beiden aktiviert, außer Sie haben sie selbst
  deaktiviert; ein Wert in anderer Einheit wird nicht angezeigt;
  Heizkurve, Vorlaufgrenzen und Raumeinfluss nur für
  Fachkundige und standardmäßig deaktiviert. Fußpunkt und minimale
  Vorlauftemperatur bleiben nicht über Endpunkt und maximaler
  Vorlauftemperatur. Diese Einstellungen wirken nur bei witterungsgeführter
  Regelung; sonst wird eine Änderung abgelehnt. Die Aufheizgeschwindigkeit
  ist vom Hersteller abgeschaltet und wird nie geschrieben. Eine Einstellung
  ohne Steuerung (nicht schreibbar, nur ein Saisonbetrieb, ohne Grenzen)
  zeigt ab 0.9.0 ihr Lesesensor, ein standardmäßig aktivierter
  Diagnosesensor; bestehende Entitäten behalten ihre Einstellung. Seit
  0.9.3-beta.7 (erwartet, an keiner echten Anlage getestet): Auswahl
  **Regelungsart** (witterungsgeführt oder raumgeführt, standardmäßig
  deaktivierte Konfigurationsentität, nur bei beschreibbarem Wert
  `weather` oder `room`; **sie ändert, wie der Heizkreis geregelt
  wird**) und Schalter **Feuchte-Synchronisation Kühlung** (`true`/`false`,
  seit 0.9.3-beta.8 standardmäßig aktiviert, nur wenn der Regler den Wert
  listet). Heizsystem-
  und Raumregelungsart werden nie geschrieben: Eine geänderte Heizsystemart
  setzt die Einstellungen der Heizkurve auf ihre Vorgaben zurück, worauf
  EasyControl und MyMode hinweisen; ändere sie dort.
- **System:** Anzeige- und Ursachencode, Anlagendruck, Raumluftfeuchte,
  verriegelnde Störung (bis zum manuellen Reset), blockierende Störung,
  Wartung fällig, Nachfüllen erforderlich (seit 0.9.3-beta.7 je Discovery
  einmal direkt gelesen, auch wenn der Regler den Wert nicht nennt;
  erwartet, ungetestet); „Heizbetrieb“, „Warmwasserbereitung“ und
  „Heizstab“ aus den Statussymbolen des Reglers (standardmäßig aktiv,
  erwartet, ungetestet); als deaktivierte Diagnosesensoren die Anbindung
  des Wärmeerzeugers (EMS, OpenTherm, IRTS, Ein/Aus, Wärmeübergabestation;
  nur der Komponententyp wird gelesen), die Busverbindung, „Wärmeerzeuger
  verbunden“ (nur lesend, nie ein Schalter) und bei Wärmeerzeugertyp genau
  `Hybrid` Kompressorstatus, maximale Vorlauftemperatur und Smart-Grid-Modus
  (erwartet, ungetestet); eigene Texte für
  Funkgerätestörungen; Klasse 18/20 als Wartung; Warnungen und Wartung
  optional in der Glocken-Benachrichtigung; eine Störungszeit ohne
  Zeitzone gilt als Ortszeit in der Zeitzone von Home Assistant; Meldungen
  für Fachleute oder
  Installateure (Anzeigeebene 0, 2 oder 4) nur unter „Aktive Meldungen“,
  siehe [Störungen](faults.md#display-levels-on-room-controllers). Die
  Raumluftfeuchte erscheint als Wert in %; eine Komfortbewertung (zu trocken,
  behaglich, zu feucht) wie in EasyControl und MyMode gibt es nicht, Feuchte
  und Raumtemperatur stehen für eigene Vorlagen bereit.
- **Modulversionen** (seit 0.9.3-beta.7): Firmwareversion und Build des WLAN-Moduls
  sowie Betriebssystem- und Anwendungsversion des HomematicIP-Moduls als
  standardmäßig deaktivierte Diagnosesensoren; einmal gelesen, auch wenn der
  Regler sie nicht listet. Netzwerkname, Adressen und MAC-Adresse bleiben
  ausgeschlossen. *Erwartet, ungetestet.*
- **Temperatur-Offset des Reglers** (seit 0.9.3-beta.7, erwartet, an keiner
  echten Anlage getestet): Zahl, standardmäßig deaktivierte
  Konfigurationsentität, nur wenn der Regler den Wert als beschreibbar mit
  Grenzen in °C oder K meldet; Werte außerhalb der Grenzen oder der
  Schrittweite werden ohne Senden abgelehnt. Der bisherige Lesesensor
  behält seine ID und bleibt deaktiviert.
- **Weitere Einstellungen und Messwerte (erwartet, ungetestet):**
  Schalter „Auto-Abwesenheit“ und „Benachrichtigungslicht“ (Zeichenketten
  `true`/`false`, seit 0.9.3-beta.8 standardmäßig aktiviert, nur bei genau
  diesen Werten),
  Binärsensor „Heimkehr erwartet“, Sensor „Prognose Heimkehr“ (Minuten),
  „Einstellung Präsenzsensor“ und Binärsensor „Hydraulischer Abgleich“
  (nur lesend), „Solar-Gesamtertrag“ (kWh, `total_increasing`) und
  „Warmwassersystem“. Die Nutzerliste der Auto-Abwesenheit wird nie
  gelesen. Seit 0.9.3-beta.7 zusätzlich der Schalter „Hydraulischer
  Abgleich“ (`true`/`false`, standardmäßig deaktivierte
  Konfigurationsentität; **wirkt auf alle Ventile**, ohne zusätzliche
  Rückfrage; erwartet, an keiner echten Anlage getestet).
- **Lesewerte mit `true`/`false`** (seit 0.9.3-beta.7): Der Lesewert jeder
  Einstellung, die der Regler mit den Zeichenketten `true`/`false` meldet,
  zeigt wie ein Schalter ein oder aus: Kindersicherung (ohne Schalter, weil
  nicht schreibbar, ist ihr Lesewert eine aktivierte Diagnose-Entität),
  Repeater-Funktion, Abwesenheit, Kaminfunktion, Auto-Abwesenheit,
  Benachrichtigungslicht, Hydraulischer Abgleich und
  Feuchte-Synchronisation Kühlung sowie die nur lesenden Werte Flüstermodus
  und Ventilkalibrierung. Bis 0.9.3-beta.6 zeigten Kindersicherung,
  Abwesenheit und Flüstermodus den Rohwert; Automationen, die sie mit
  `true` oder `false` vergleichen, brauchen `on` bzw. `off`.
- **Energiehistorie:** Tageswerte als Statistiken mit dem Zusatz
  „(kWh erwartet)“, weil die Einheit nicht bestätigt ist. Gas kommt seit
  0.9.3-beta.7 immer als kWh („Gas Heizen (kWh erwartet)“), gleich welche
  Gaseinheit am Regler gewählt ist – bewusst abweichend von der sonstigen
  Regel, Einheiten nie zu raten; die Diagnose zeigt die gewählte Einheit
  als `gas_unit`. Wirken die Gaswerte falsch, bitte mit Diagnose und dem
  Wert aus Regler oder App für denselben Tag auf GitHub melden. Die
  Erstfüllung liest die ganze Historie (seitenweise, im selben Limit, bei
  langer Historie auch länger als einen Tag). Nach dem Update liest ein
  bestehender Import die ganze Historie einmal erneut und schreibt danach
  alle Summen in einem Zug neu (gleiche Statistik-IDs, Fortsetzung ab der
  Zeile vor dem ältesten Gerätetag, nie rückwärts); so kommen ältere Tage
  und bisher ausgelassene Gaswerte dazu. Ein Korrekturfaktor für
  Kesselwerte (`/energy/offset`) wird auf Kesselwärme und Gas angewandt
  (kein Wert oder 0 = 100 %, ungültig = nicht angewandt); ändert er sich,
  wird die ganze Historie mit dem neuen Faktor neu eingelesen. Ab Firmware
  5.3.0 kommen abgeschlossene Tage mit Stundenwerten stündlich in dieselben
  Statistiken, nur wenn die Stunden die Tagessumme ergeben (0,05 kWh
  Toleranz); nach einem erneuten Lesen der ganzen Historie stehen Tage, die
  älter als 31 Tage sind, wieder als eine Tageszeile da. Reichen die Anfragen
  eines Laufs nicht für alle Seiten der Stundenwerte, setzt der nächste Lauf
  an der Seite des unfertigen Tages fort (seit 0.9.3-beta.8). Kostenstatistiken „… Kosten (berechnet)“ für Strom und Gas mit
  den im Regler hinterlegten Preisen (Hybrid: Energietarife), Währung vom
  Regler, sonst die von Home Assistant; der Preis gilt ab dem nächsten
  neuen Tag; beim erneuten Lesen der ganzen Historie (einmal nach dem Update
  auf 0.9.3-beta.7 und nach einem neuen Korrekturfaktor) behalten die Tage
  der letzten 31 Tage ihren Preis, ältere Tage bekommen den aktuellen
  Preis, ihre aufgezeichneten Kosten können sich also ändern; wurde die
  Gaseinheit noch nie gelesen, antwortet der Regler darauf mit einem
  Serverfehler und hängt der Gaspreis der Energieansicht von ihr ab, wartet
  der Import auf sie (höchstens einen Tag), damit kein Tag ohne seine
  Gaskosten gespeichert wird; ohne einen solchen Preis (kein Gaspreis oder
  der Gastarif je kWh eines Hybridsystems) wartet nichts, seit
  0.9.3-beta.8 auch nicht bei einem Regler, dessen Wärmequellentyp eine
  reine Wärmepumpe ist (sie verbrennt kein Gas, auch wenn der Regler einen
  Gaspreis meldet); nach dem Update
  auf 0.9.3-beta.7 liest der erste Lauf die Gaseinheit neu, bevor er etwas
  bepreist, außer die Vorversion hatte schon kWh gelesen; der Gastarif eines Hybridsystems gilt je kWh, der Gaspreis
  der Energieansicht je gewählter Gaseinheit; bei der Einheit Liter rechne ich die kWh erst in Liter um
  (die Ansicht des Reglers multipliziert direkt und liegt etwa zehnfach zu
  hoch). Umweltenergie (berechnet) = Wärmepumpenwärme minus
  Wärmepumpenstrom für Heizen, Warmwasser, Kühlen und gesamt, Kühlung
  enthalten; ein Tag kann negativ sein, die Summe also sinken. Die älteren
  Schlüssel `eCH`/`eHW` zählen je nach Wärmeerzeuger als Wärmepumpenstrom
  oder als Gas; meldet der Regler seinen Wärmeerzeugertyp mit einem
  Serverfehler, warten diese Tage bis zu 24 Stunden ab dem ersten Fehler
  (auch über einen Neustart) und jeder Lauf liest den Typ erneut, erst
  danach kommen sie ohne diese beiden Werte; die Statistik-IDs enthalten
  statt der Gateway-ID ein Kürzel, das mit der Instanz-ID von Home
  Assistant als Schlüssel gebildet wird (HMAC-SHA256) und nach erneutem
  Hinzufügen und nach einer wiederhergestellten Sicherung gleich bleibt;
  jeder Lauf liest ab dem zuletzt gelesenen Tag erneut; ein neu begonnener
  Import setzt vorhandene Statistiken fort; Auswahl im Energie-Dashboard
  selbst, Löschen unter **Entwicklerwerkzeuge → Statistiken**; alle drei
  Stunden höchstens acht Anfragen (Stundenwerte und erneutes Lesen
  eingeschlossen). Ob das Energie-Dashboard eine externe Kostenstatistik
  als Kosten auswählen lässt, hängt von Home Assistant ab. Den
  EcoDesign-Export von EasyControl und MyMode gibt es nicht; die
  Energiehistorie steht bereits in den Statistiken von Home Assistant. Alles
  erwartet, an keiner echten Anlage getestet.
- **Energie-Einstellungen:** Strom letzte 24 h und Strom Tagesmittel 30 Tage
  (welches Gerät gemessen wird, ist offen), Korrekturfaktor Kesselwerte
  (Diagnose), Anzeigeeinheit Gas, Gasart, Währung (dekodiert angezeigt),
  Strom- und Brennstoffpreis, Jahresziele Strom/Gas/Öl und der Nachttarif
  (Schalter, Preis, Beginn, Ende). Alles standardmäßig deaktiviert; eine
  Steuerung nur, wenn der Regler den Wert als beschreibbar meldet, sonst ein
  Lesesensor. Die Discovery liest die Historienpfade nie. Erwartet, an
  keiner echten Anlage getestet.
- **Funkgeräte:** Seit 0.9.3-beta.8 heißt ein neues Funkgerät wie sein
  Eintrag in der Geräteliste (der Name aus der App); ohne Namen wie bisher
  nach Typ und Listen-ID. Vorhandene Geräte behalten Namen und Entitäts-IDs.
  Batterie, Funksignal, Firmware, Ventilwerte und
  Flüstermodus (nur lesen), Ventilproblem (auch bei wartender
  Ventiladaption); Kindersicherung (seit 0.9.3-beta.8 standardmäßig
  aktiviert), Temperatur-Offset und Empfindlichkeit der
  Fenster-offen-Erkennung (standardmäßig deaktiviert; nur die Stufen, die
  Grenzen und Schrittweite des Geräts erlauben; beide sind
  Temperaturdifferenzen: Grenzen in °C, K oder ohne Einheit gelten gleich,
  innerhalb von ±10 K, in °F gibt es keine Steuerung). Seit 0.9.3-beta.7
  (erwartet, an keiner echten Anlage getestet, standardmäßig deaktiviert):
  Taste **Ventil kalibrieren** je Heizkörperthermostat mit beschreibbarem
  Wert (das Ventil fährt seinen ganzen Weg; das Ergebnis aus dem
  Ventilstatus binnen einer Minute steht im Attribut `calibration_result`:
  `running`, solange gelesen wird, dann `confirmed`, `problem` oder
  `sent_not_confirmed`; ein zweiter Druck in dieser Zeit wird ohne Senden
  abgelehnt)
  und Schalter **Repeater-Funktion** für Zwischenstecker-Repeater (ist der
  Wert nicht schreibbar, gibt es keinen Schalter, und die Lesung zeigt die
  Repeater-Funktion als ein oder aus, eine aktivierte Diagnose-Entität). Der
  Flüstermodus wird nie geschrieben. Funkgeräte werden am Regler oder in der
  App EasyControl bzw. MyMode angelernt und entfernt: Das Anlernen braucht den
  Funkschlüssel des Geräts, den die Integration nie liest.

Vor jeder Änderung einer Raumregler-Einstellung lese ich den Wert, seine
Grenzen und seine Kennzeichen frisch vom Regler; schlägt das fehl, wird
nichts gesendet und die letzte Lesung bleibt. Jede Änderung wird genau
einmal gesendet und nach 1, 2, 4 und 8 Sekunden zurückgelesen; bleibt sie
unbestätigt, wird der Wert mit dem nächsten Zyklus (innerhalb einer Minute)
erneut gelesen.

Eine Einstellung, die der Regler als **nicht verfügbar** meldet, bekommt
keine Steuerung (eine bestehende Entität wird nicht verfügbar). Eine
**verfügbare, aber nicht genutzte** Einstellung bleibt mit ihrem Wert
sichtbar; eine Änderung wird ohne Senden mit einer eigenen Meldung
abgelehnt, wie in EasyControl und MyMode, die eine solche Einstellung sperren. Die Heizkreis-Einstellungen hängen nicht an „genutzt“; eine
genutzte, aber nicht verfügbare bleibt sichtbar und gesperrt. Ausnahmen sind
der Saisonbetrieb und die Sollwertoptimierung: Sie folgen den beiden Regeln
davor. Messwerte
betrifft das nicht. Auch das ist erwartet, ungetestet.

Scheitert ein Abruf ohne Antwort (keine Verbindung, Zeitüberschreitung,
Serverfehler, Anfragelimit), werden die Entitäten des Raumreglers nicht mehr
eine Minute lang nicht verfügbar: Boost-Schalter und -Zahlen, Saisonbetrieb,
Warmwasser-Sensoren und Desinfektionszeit, Empfindlichkeit der Fenster-Erkennung
und Ventilprobleme der Funkgeräte, die Programmauswahl und der
Ereigniskalender behalten ihre letzten Werte, solange höchstens drei Abrufe in
Folge scheiterten und der Ausfall weniger als fünf Minuten zurückliegt, wie die
allgemeinen Steuerungen und jede andere Cloud-Familie. Zonen, Funkgeräte-Werte,
System- und Climate-Entitäten blieben schon bisher innerhalb der Gültigkeit
ihrer Lesungen angezeigt. Eine Änderung wird in dieser Zeit mit der Meldung,
dass die Cloud nicht erreichbar ist, abgelehnt und nichts gesendet; jede
Änderung liest die Einstellung vorher frisch. Abgelehnte Anmeldung, gestoppte
Quelle, unerwarteter Fehler und eine ausdrückliche Antwort wie 403 oder 404
werden nie gehalten, siehe
[kurze Cloud-Störung](reading-validity.md#a-short-cloud-blip). Erwartet, an einem
echten Regler noch nicht beobachtet.

Beantwortet die Cloud den Produkttyp eines Raumreglers
(`/gateway/productType`) mit HTTP 400, während seine übrigen Daten ankommen,
meldet sie das Gerät als nicht unterstützt. **Einstellungen → System →
Reparaturen** zeigt dann „Die Cloud meldet diesen Raumregler als nicht
unterstützt“, das Protokoll enthält eine Warnung, und die Diagnose zeigt
`product_type_status: 400` unter `cloud_data_access`. Der Hinweis endet,
sobald die Cloud den Produkttyp meldet, oder beim Neuladen der Integration.
Ein 400 ohne jede andere Antwort des Gateways bleibt eine gewöhnliche
fehlgeschlagene Anfrage. Erwartet, an einem echten Regler noch nicht
beobachtet.

Die Discovery liest höchstens 512 Pfade, die Einstellungen der Funkgeräte
haben einen eigenen Deckel von 192 Pfaden. Eine HTTP-500-Antwort auf eine
Katalog- oder Zusatzabfrage gilt als „fehlt“ und beendet die Discovery
nicht, solange die Cloud antwortet: Ein Abruf, der nur solche Abfragen
enthält, nimmt einen bereits gelesenen Pfad mit; antwortet keiner, gelten die
500-Antworten als Ausfall. Die einzelnen
Ereigniseinträge (`/events/evN`, `/events/activeEvent`) werden nie gelesen.
