<!-- site:en -->

# Room controllers (TC100.2, CT200)

Room controllers of the RRC 2.0 platform, such as the TC100.2 and the CT200,
connect only through the cloud. The integration recognises them by their
resources (device type `rrc2`, product type `RRC 2.0` or RRC zones), never by
a model name. This page describes what the integration offers for them, what
has been confirmed on a real controller and what is expected but untested.
The technical details of the zones, schedules and discovery are in
[RRC zones and schedules](rrc-zones-and-schedules.md).

## What is confirmed

So far a TC100.2 (controller firmware 05.04.00, a system with five zones) has
confirmed with this integration (issues 113 and 122):

- the zone readings (room temperature, active setpoint, zone names),
  switching a zone between manual mode and the schedule
  (`userMode` `manual`/`clock`) and changing the manual setpoint of a zone;
- the following changes, each checked in the manufacturer's app and set back
  afterwards:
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
- the discovery completes, and every zone gets its program select with the
  program names from the controller;
- the **Advance next switch point** button, checked in
  the manufacturer's app; the follow-up reading after a zone change shows in
  the diagnostics six to eight seconds after each change;
- readings that look right: the climate of each zone with
  its next setpoint and zone status, the window sensors, the system pressure,
  the outdoor temperature, the humidity, the display and cause code, the
  boost settings, the away temperature, and the hot water mode and
  temperature. The eight radiator thermostats of that system appear as
  separate devices in the right areas, with their battery and valve state.

Everything else on this page is **expected, untested**: it is built and
tested with simulated data in the shapes of the observed TC100.2 answers and
of constructed controller data, but nobody has tried it on a real controller
yet. The diagnostics name the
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
| Editing switch points | Expected, untested; the program form of a TC100.2 (with `name`, day programs without the weekday) is accepted |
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
  warning the zone goes on heating: the action is heating
  while the valve is open or the active setpoint lies above the room
  temperature, otherwise idle, and without these readings the last action
  stays. The valve opening and the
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
  allows writing them (the system's settings enabled by default). A switch
  shows `on` or `true` as on and `off` or `false` as off (any other value
  as unavailable) and always writes `on` or `off`; a read-back of `true`
  or `false` confirms the change. A zone switch is refused while
  the controller does not offer the system's open window detection (not
  available). *Turning a zone's detection off and on is confirmed on a
  TC100.2; the system's settings are expected, untested.*

- **Missing limits** (*expected, untested*): where the controller reports no
  limits for the manual setpoint of a zone, 5 to 30 °C in steps of 0.5 count,
  as in the app; the temporary setpoint counts from the lowest manual
  setpoint up to 30 °C. A zone reported in °F still gets no target.
- **Room name and room icon** (*expected, untested on a real installation*):
  a text entity for the room name and a selection for the room icon per zone,
  configuration entities disabled by default, only where the controller
  reports them as writable. The name is sent in Base64 like the app (1 to 32
  bytes of text) and confirmed by reading it back decoded; a name changed on
  the controller in the meantime is not overwritten. The icon offers the
  values the controller lists, otherwise the 14 room types of the app; an
  unknown current icon is shown and never sent. The icon is also a disabled
  reading. Over a short cloud blip the room name stays shown and refuses a
  change unsent; it turns unavailable once the outage outlasts that hold.
  Room names are your own data: they stay out of the diagnostics.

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
  schedule, like the app, also where the controller reports no lowest value
  (only an explicit lowest value above 0 leaves it out); a zone that already reports 0 shows this option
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
  *expected, untested on a real installation*): starts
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
  not used by the action. With several boost switches,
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
- **Fireplace function:** a switch, enabled by default.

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
  chosen again after comfort. A hybrid system counts like a
  boiler here: off, comfort and own program, plus the eco levels while the
  controller reports one. On these systems, after you switch away from an
  eco level, it is offered again only once the controller reports it. A controller that sends an empty list of modes
  keeps the mode as a reading only, so nothing is guessed; the diagnostics
  count such lists (`operation_mode_options_empty`). Both cases are expected,
  untested. If the controller reports the hot water mode as not available,
  there is no water heater entity.
- The hot water setpoint (`temperatureLevels/high`) as a number, named
  **Hot water setpoint**, apart from the measured hot water temperature next
  to it. Its entity ID follows this name (`number.…_hot_water_setpoint`); an
  entity ID or a name you set yourself stays. It follows the step the
  controller reports; without one, it takes 0.5 °C steps from its minimum
  (expected, untested). Above 60 °C a notice about the risk of scalding
  follows a confirmed change.
- **Extra hot water:** a switch and its duration in minutes. The switch does
  not turn on while the duration is 0; set the duration first. In
  **Operate appliance** the duration is written before the switch.
- **Thermal disinfection:** a switch, the weekday, the start time (in
  five-minute steps, unless the controller reports another step) and the
  result of the last run. The switch, the day and the start time
  are enabled by default for new installations, where the controller reports
  them as writable (a control reported as not writable is not created);
  entities you already have keep their state. Switching the disinfection off
  writes at once and then shows a persistent notice that it protects the hot
  water against Legionella; switching it on removes the notice. Without a
  list of days from the controller, "every day" is offered only on a heat
  pump alone, or while the controller reports it. The read-only sensor of
  the start time (disabled by default) shows it as a time of day ("03:30"),
  with the attribute `minutes_after_midnight`. Expected, untested.
- **Current hot water schedule level** (disabled by default): the level of
  the hot water program right now, calculated from its switch points and the
  controller's clock. It shows the levels as the program names them; with a
  boiler, eco and eco+ may mean off. The clock is read as
  `/gateway/DateTime` or as `/gateway/dateTime`,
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
  heating limit, enabled by default, and night setback by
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
  °C) as a diagnostic sensor, disabled by default. On an installation set up
  before 0.9.3 these were disabled diagnostic sensors with technical names;
  they keep their entity IDs, and on the update the first two are enabled
  unless you disabled them yourself. A value in another unit is not shown (no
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
- **Control strategy** (*expected, untested on a real installation*): a
  selection between weather-compensated and room-controlled control, a
  configuration entity disabled by default. It exists only while the
  controller reports the leaf as writable and its current value is one of the
  two; a circuit without a choice (`none`) keeps the reading. **It changes how
  the heating circuit is controlled**: change it only if you know what your
  system needs. A change reads the value again, is sent once and read back;
  after a change to weather-compensated control the heating curve and the
  other settings above accept changes again without a restart.
- **Cooling humidity synchronisation** (*expected, untested on a real
  installation*): a switch over the strings `true`/`false`, a configuration
  entity enabled by default, only on a controller with cooling that lists the
  leaf as writable. A controller that does not list it is never asked for it.
- **Installer settings** (*expected, untested on a real installation*):
  the heating system type of heating circuit 1 (radiators, underfloor
  heating, convectors) and the EMS interface (on or off, only from controller
  firmware 1.7.1) are changed only under **Configure → Room controller
  installer settings**, never by an entity or an automation. The entry
  appears only while the controller reports one of them as writable with a
  known current value and the cloud can be used (after a cloud outage that
  outlasts its short hold the entry is gone until the cloud answers again).
  The dialog shows the current value (for the heating system type also the
  current heating curve values), then a page that names the change by the
  names of the selection (for example "Radiators" to "Underfloor heating")
  and needs a confirmation. The value is read again right
  before the one request and must still be the one shown; the change is read
  back and never repeated. **Changing the heating system type resets the
  heating curve settings on the controller**: after the change every heating
  curve value is read again, so check them. **Switched off, the EMS interface
  no longer passes demands to the heat generator**: heating and hot water can
  stop.
- **Room control type** and **heat-up speed** (*expected, untested on a real
  installation*): a selection each, a configuration entity disabled by
  default, only over the values the controller lists (at least two) and only
  where it reports the leaf as writable. Without such a list they stay
  disabled readings.
- A setting that the controller reports but that gets no control, for
  example because it is not writable, has a single season mode or reports
  no limits, is shown by its read-only sensor: a diagnostic sensor enabled
  by default. While the control exists, the sensor stays a disabled duplicate.
  This applies only to entities created with 0.9.0 or later; an existing
  sensor keeps its setting, and you can enable it under **Settings → Devices &
  services → Entities**. The same holds for the temperature of the open window
  detection of the system.

## System, faults and maintenance

*The display and cause code, the system pressure and the humidity look right
on a TC100.2; everything else is expected, untested.*

- Sensors for the display code, the cause code, the system pressure (only
  with the unit bar) and its status, and the indoor humidity. The
  maintenance request text, the controller's air, chip and board
  temperatures and the firmware update state are disabled by default. The
  indoor humidity is shown as a value in % and read with the live values
  (at least every minute), like the system pressure. A comfort rating (too dry,
  comfortable, too humid) like in the EasyControl and MyMode apps is not
  offered; the humidity and the room temperature are both available for your
  own templates.
- **Module versions:** the firmware version and build of the
  Wi-Fi module and the operating system and application version of the
  HomematicIP module, as diagnostic sensors disabled by default; read once,
  also when the controller does not list them. The network name, addresses
  and the MAC address stay excluded. *Expected, untested.*
- **Other texts:** every other text the controller sends becomes a
  diagnostic sensor, disabled by default, for example the display and
  housing type, the region and localisation, the operating mode, the clock
  type and start-up times, the eco display and the eco factors, the type of
  a heating circuit and its room control, and the state of a hot water
  circuit. Static values such as the types are read once; the others every
  hour while their sensors are disabled and every 15 minutes (30 minutes in
  the cloud-friendly mode) once you enable one. Identifiers, names and
  network data stay excluded (in any spelling; a state, mode, type or
  version stays), and so does a text that another entity already shows.
  On and off show translated, every other text (such
  as start or stop) as reported; in a text, line breaks and tabs show as
  spaces, control characters are removed, and it shows at most 255
  characters. *Expected, untested.*
- **Controller temperature offset** (*expected, untested on a real
  installation*): a number for the controller's own
  temperature offset, a configuration entity disabled by default, only
  while the controller reports it as writable with limits in °C or K. A
  value outside the limits or off the step the controller reports is
  refused without sending; a change is read back. The offset is a
  temperature difference. The former reading keeps its entity ID and stays
  a disabled diagnostic sensor. The offset of a radio device (see below) is
  a separate setting with its own name.
- Binary sensors **Locking fault** (the appliance is locked out until a
  manual reset), **Blocking fault** (clears on its own), **Maintenance due**
  and **Refill needed**. The refill flag is read once per
  discovery also when the controller does not list it; a controller without
  it answers HTTP 500 and gets no sensor. *Expected, untested.*
- **Heating operation**, **Hot water preparation** and **Electric heater**
  (binary sensors, enabled by default), derived from the controller's
  status icons (`/gateway/ui/icons`): heating and hot water are on or off
  only when an icon says so, otherwise unknown; the electric heater is off
  in every valid list without its icon. The list may have any length (the
  first 64 entries count); an entry that is no text or longer than 32
  characters counts as one unknown icon, and the rest of the list stays
  valid. The heating sensor lists the known icons in its attribute
  `icons`; an unknown icon is only counted in the diagnostics. The icons
  are read with the live values. *Expected,
  untested.*
- **For diagnostics, disabled by default** (*expected, untested*):
  - **Heat generator connection**: EMS, OpenTherm, IRTS, on/off or heat
    interface unit, from the component list of the controller (only the
    component type is read, no serial number or version). Without a
    component list it shows EMS; while the list is not read, the sensor is
    unavailable. The attribute `appliance` names the appliance: no
    appliance, heat pump or EMS, or the connection.
  - **Bus connection** (wired, wireless or none; `unknown` shows as *Not
    set up yet*; another text as it is).
  - On a system whose heat source type is any hybrid type (`Hybrid`,
    `Hybrid_Gas` or `Hybrid_Oil`, in any letter case): **Compressor status
    (hybrid)** (another status shows as it is, never as OK), **Maximum
    supply temperature (hybrid)** (in °C; a value without a unit counts as
    °C, another unit gives no value) and **Smart grid mode** (blocked,
    normal, preferred, forced; another number shows as unknown). Other
    systems never read these values.
  - **Heat generator modulation** (in %) and **Heat generator eco value**
    (no unit; the controller reports none) from the controller's modulation
    list (`/heatSources/modulation`), read with the live values. An entry
    that is no number, or a modulation outside 0 to 100 %, shows as unknown,
    never as 0. A controller without this list is asked for its current
    modulation (`/heatSources/actualModulation`) instead, which then shows
    as **Actual modulation**, as on other gateways.
  - **Heat generator connected**: a binary sensor, and a switch
    (*expected, untested on a real installation*; a configuration entity
    disabled by default) where the controller reports the leaf as writable
    with exactly `true`/`false` and does not mark the setting as unused or
    unavailable. **Off means the controller runs without a heat generator** (power supply only): it then no longer passes heating
    or hot water demands on. A change is sent once, read back and never
    repeated.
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
- **Display levels:** only a notification at the user's display level 8
  can turn on System fault and show in the bell. One that the controller
  marks for experts or installers (display level 0, 2 or 4), and one
  without a display level or with another one, stays listed under Active
  notifications as information. A notification without a usable class
  counts as a fault at display level 8 and as information otherwise. See
  [display levels on room controllers](faults.md#display-levels-on-room-controllers).

## Further settings and readings

*Expected, untested on a real plant: the leaf names and JSON types were seen
on a TC100.2, nothing was switched or compared against the app.*

- **Automatic absence** and **Notification light** are switches over the
  strings `true`/`false`, enabled by default. They exist only while the
  controller offers the leaf as writable with these two values; a plant that
  reports another format gets no switch. The list of users of the automatic
  absence is never read, nor a user's name, phone number, e-mail address,
  address or location.
- **User 1 absent**, **User 2 absent** and so on: one binary sensor per user
  of the automatic absence, on while the controller reports the user away
  (`true`/`false`, also inside an object with the field `away`), disabled
  by default and named by the user's number only. Only each user's away
  status is read: user 1 once per discovery, each further user once the one
  before answered (up to 16). Nothing is written, so the app's geofencing
  keeps deciding; a stored inventory and the diagnostics keep no value of
  it. *Expected, untested.*
- Binary sensor **Coming home expected** (the controller's coming-home flag)
  and sensor **Coming home prediction** (the controller's value in minutes,
  disabled by default).
- **Presence sensor setting** (the controller's text value, disabled by
  default, diagnostic) and a switch **Presence sensor** (*expected, untested
  on a real installation*; a configuration entity disabled by default) where
  the controller reports the leaf as writable: on writes `high`, off writes
  `disable`, as the app does. The switch exists only where the controller
  lists both values, or lists none and currently shows one of the two (in
  any letter case); with another level (such as `medium`) and no list there
  is no switch. A reading of another level shows as off.
- **Splash screen** and **time zone** (*expected, untested on a real
  installation*): a selection each, a configuration entity disabled by
  default, where the controller reports the leaf as writable. The splash
  screen offers off, weather and clock (those the controller lists among
  them); the time zone offers the IANA time zones (such as
  `Europe/Berlin`), no free text. The time zone is also a disabled
  diagnostic sensor.
- **Hydraulic balancing** (*expected, untested on a real installation*): a
  switch over the strings `true`/`false`, a configuration entity disabled by
  default, only while the controller reports the leaf as writable with one of
  these values. **It acts on every valve of the system**, and a wrong setting
  may only show much later; there is no extra confirmation step. A change
  reads the value again, is sent once and read back. The binary sensor
  **Hydraulic balancing** (disabled by default, diagnostic) exists as well.
- **Readings of `true`/`false`:** the reading of
  every setting the controller reports with the strings `true`/`false`
  shows on or off, as a switch does: child lock, repeater function, away
  mode, fireplace function, automatic absence, notification light,
  hydraulic balancing and cooling humidity synchronisation, the whisper
  mode and the valve calibration. Before 0.9.3 the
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
- The EcoDesign export itself is not offered (nothing is started or
  cancelled); the energy history is already in the Home Assistant
  statistics. Its status (`/energy/exportStatus`, the text as reported) and
  coefficient (`/energy/exportCoefficient`, a number without a unit) are
  read like the other settings of the energy view and shown as the
  diagnostic sensors **EcoDesign export status** and **EcoDesign export
  coefficient**, disabled by default. *Expected, untested.*
- Only completed days are imported. A first import reads every day the
  controller keeps, page by page from its oldest day, with the same limit
  of eight requests per run; a long history can take more than a day.
  Changed days are recalculated up to 31 days back.
- **Reading the whole history again once:** after an update from a version
  before 0.9.3 an existing import reads the whole history once more, next to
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
  values, the next run goes on at the page of the unfinished day; after the
  last page the next run
  starts at the first page again.
- **Costs (calculated):** for the electricity and gas values a cost
  statistic is imported next to each value, named "… cost (calculated)",
  using the prices stored in the controller: on a hybrid system the energy
  tariffs (oil or gas by the heat source type), otherwise the electricity
  and gas prices of the energy view. The currency is the one set on the
  controller, otherwise the one of Home Assistant. A day is priced when it
  is imported, so a price change applies from the next new day on; a first
  import prices all days with the current price. When the whole history is
  read again (once after an update from a version before 0.9.3, and after a new
  correction factor), the days of the last 31 days keep their price; older
  days are priced with the current price, so their recorded costs can
  change. If the gas unit has never been read, the controller answers it
  with a server error and the gas price of the energy view depends on it,
  the import waits for it (at most a day) so that no day is stored without
  its gas cost; without such a price (no gas price, or the per-kWh gas
  tariff of a hybrid system) nothing waits. Nothing waits either on a
  controller whose heat source type is a heat pump alone: it
  burns no gas even if the controller reports a gas price. After an update
  from a version before 0.9.3 the first run reads the gas unit again before it
  prices anything, unless the previous version had already read kWh. The gas
  price of the energy view is per unit of the selected gas unit, so the kWh
  are converted first (natural gas or LPG per m³, MBtu, litres); the gas
  tariff of a hybrid system is a price per kWh and is used as it is. For
  litres the kWh are converted to litres before the price is applied; the
  controller's own view multiplies the kWh directly by the litre price, which
  comes out about ten times higher. An oil hybrid is always priced per litre.
  Without a valid price there is no cost statistic. Whether the **Energy**
  dashboard lets you choose such an external cost statistic depends on Home
  Assistant.
- **Environmental energy (calculated):** the heat of the heat pump less its
  electricity, for heating, hot water, cooling and in total
  ("Environmental energy … (calculated, kWh expected)"). Cooling is
  included, and a day on which the electricity exceeds the heat counts
  negative, so these sums can go down. For cooling this part is the cooling
  energy less the electricity, as in the app; physically it is no
  environmental energy (while cooling, the heat pump gives heat off to its
  surroundings).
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
| `/energy/offset` | Diagnostic sensor "Boiler values correction factor" (%); also a number within the reported limits where the controller reports it as writable (0 is never rewritten to 100) | disabled |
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
below the controller, with its zone as the suggested area. A new device
takes the name its list entry carries (the name
given in the app, sent in Base64 like the zone names); without one it is
named after its type and list ID (for example "Radiator thermostat 2"). A
device created by a version before 0.9.3 keeps its name and entity IDs. *On a
TC100.2 the eight radiator thermostats appear as separate devices in the right
areas, and their battery and valve state look right.*

- **Read** *(otherwise expected, untested):* "Battery low" (enabled),
  "Radio signal" (disabled by default) and the firmware version; for
  radiator thermostats also the valve opening, the maximum valve opening,
  the temperature at the valve, the valve state and the whisper mode (quiet
  valve motor operation), all disabled by default, and a binary sensor
  "Valve problem" (enabled). It is on while the valve reports that it is too
  tight, that its adjustment range is too big or too small, that it is in an
  error position, or that its adaption waits (for example because the
  thermostat is not mounted correctly); its attribute `valve_problems` names
  the states. Disabled by default as well: the radio protocol of every
  device (read once) and the temperature gradient of a radiator thermostat
  in K/s (read every hour while it is disabled, once enabled every 15
  minutes, 30 minutes in the cloud-friendly mode).
  Both are read after all other device values, so a controller with very
  many devices leaves them out first.
- **Room and name** (*expected, untested on a real installation*): where
  the controller reports the room of a radio device (`/devices/deviceN/zone`)
  or its name as writable, a selection **Room** (the rooms of the
  controller's list, named after them) and a text **Device name**,
  configuration entities disabled by default. The controller itself gets
  neither, and a device the controller marks as fixed in its room gets no
  room selection. A change reads the value again right before the one
  request and is refused, with nothing sent, when the controller shows
  another value by then; it is sent once (the room as a whole number within
  the reported limits, the name in Base64 with 1 to 32 bytes of printable
  text) and read back, never repeated. Both are read after all other device
  values, about once an hour; the room's reading is a disabled diagnostic
  sensor **Room (state)**. Device names are your own data: they stay out of
  the diagnostics.
- **Settings** *(expected, untested):* the child lock (enabled by
  default), the temperature offset (only while the device uses
  it) and the sensitivity of the open window detection (high, medium, low),
  both disabled by default. Where the
  child lock is not writable, there is no switch; its reading shows the
  child lock as on or off (a diagnostic entity, enabled). The
  sensitivity offers only the levels that lie within the limits and on the
  step the device reports; a missing limit counts as the app's (0.5 or 2.5),
  so a device without limits offers all three levels and only their values
  (0.5, 1.5, 2.5) are written. With limits that leave fewer than two levels
  there is no selection, and the diagnostics count it as
  `window_sensitivity_too_few_options`. A level read from the device that
  its limits do not offer (set elsewhere) is listed too, so the selection
  shows it, but only an offered level is sent. The real limits are not
  confirmed yet. The offset and the sensitivity are temperature differences: limits in
  °C, in K or without a unit count alike, within ±10 K; a device that
  reports them in °F gets no control.
- **Calibrate valve** (*expected, untested on a real installation*): a button
  for each radiator thermostat whose calibration leaf the controller reports
  as writable, a configuration entity disabled by default. **The valve moves
  through its whole range**; calibration can take up to a minute. A press
  reads the valve status first, sends the calibration once and then reads the
  valve status every 10 seconds for up to one minute. The attribute
  `calibration_result` shows `running` while the status is read, then
  `confirmed` (the valve reported a running or newly finished adaption),
  `problem` (the valve reported a problem state) or `sent_not_confirmed` (no
  such state within the minute), `calibration_finished_at` the time. A second
  press before the first one is sent or while the status is still read is
  refused without sending.
- **Repeater function** (*expected, untested on a real installation*): a
  switch for a plug-in repeater whose repeater leaf the controller reports as
  writable with the strings `true`/`false`, a configuration entity disabled by
  default. Where the leaf is not writable, there is no switch; its reading
  shows the repeater function as on or off (a diagnostic entity, enabled).
  Other device types are never asked for it; the diagnostics count the device
  types and the form of the leaf, without identifiers.
- **Whisper mode** (*expected, untested on a real installation*): a switch
  for each radiator thermostat over exactly the strings `true`/`false`,
  like the child lock, a configuration entity disabled by default; another
  value format gets no switch.
- **Never written:** radio devices are paired and removed on the controller
  or in the EasyControl or MyMode app: pairing needs the device's radio key,
  which the integration never reads.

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
  connected, the modulation list, the status icons, the bus connection and
  the first user's away status are read once per discovery even when the
  controller does not list them, and the hybrid values once the heat source
  type reads any hybrid type. A controller without
  them answers HTTP 500, which counts as missing (the rule above); the
  next discovery asks again.
- **Never read:** the radio key and radio identifier of each device, user,
  installer, password, location and phone data, and the single event
  entries (`/events/evN`, `/events/activeEvent`): the event lists hold the
  events, and the entries are only written. A stored inventory that still
  holds them drops them.
- **Energy history:** at most eight requests every three hours.

On the large synthetic test controller with all functions active, the setup
needs 23 batch and 8 single requests, and one hour of regular polling about
150 requests (152 measured). The zone list read every five minutes joins
batches that are sent anyway: it adds about 11 path reads per hour but no
request. See [request behavior](request-behavior.md) for the general
rules.

## A short cloud blip

A refresh that fails without an answer (no connection, timeout, server error,
request limit) does not turn the room controller entities `unavailable` for a
minute. The boost switch and its numbers, the operating season, the hot-water
sensors and the disinfection time, the window sensitivity and valve problems of
the radio devices, the heating program selection and the event calendar keep
their last values while at most three refreshes in a row failed and the outage
began less than five minutes ago, like the generic controls and every other
cloud family. The zones, the radio device values, the system entities and the
climate entities stay shown within the validity of their readings. During that
time a change is refused with the message that the cloud is not reachable, and
nothing is sent; a change always reads the setting again first. A rejected
sign-in, a stopped source, an unexpected error and an explicit answer such as
403 or 404 are never held. See [a short cloud
blip](reading-validity.md#a-short-cloud-blip). Expected, not yet observed on a
real controller.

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

Raumregler der Plattform RRC 2.0, etwa der TC100.2 und der CT200, sind nur
über die Cloud angebunden. Die Integration erkennt sie an ihren Ressourcen
(Gerätetyp `rrc2`, Produkttyp `RRC 2.0` oder RRC-Zonen), nie an einem
Modellnamen. Diese Seite beschreibt, was die Integration für sie bietet, was
an einem echten Regler bestätigt ist und was erwartet, aber ungetestet ist.
Die technischen Einzelheiten zu Zonen, Zeitprogrammen und Discovery stehen
unter
[RRC-Zonen und Zeitprogramme](rrc-zones-and-schedules.md).

### Was bestätigt ist

Bisher hat ein TC100.2 (Reglerfirmware 05.04.00, eine Anlage mit fünf Zonen)
mit dieser Integration bestätigt (Issues 113 und 122):

- das Lesen der Zonen (Raumtemperatur, aktiver Sollwert, Zonennamen), das
  Umschalten einer Zone zwischen manuellem Betrieb und Zeitprogramm
  (`userMode` `manual`/`clock`) und das Ändern des manuellen Sollwerts
  einer Zone;
- die folgenden Änderungen, jeweils in der App des Herstellers geprüft und
  danach zurückgestellt:
  - das Programm einer Zone wechseln und zurück;
  - ein vorübergehender Sollwert im Zeitprogramm und seine Taste zum
    Aufheben; Home Assistant zeigte das neue Ziel nach etwa einer Minute;
  - das Klima auf `heat` mit einem Ziel und zurück auf `auto`: Zuerst
    änderte sich die Betriebsart, dann das Ziel;
  - die Fenster-offen-Erkennung einer Zone aus- und einschalten;
  - eine eintägige Abwesenheit im Kalender anlegen und wieder löschen;
  - die Warmwasser-Betriebsart `ownprogram` → `high` → `ownprogram`;
  - den Boost ein- und ausschalten;
  - den Abwesenheitsmodus ein- und ausschalten; während er an war, wurde ein
    neues Zonenziel mit der Meldung abgelehnt, dass der Abwesenheitsmodus
    aktiv ist;
- die vollständige Discovery, bei der jede Zone ihre Programmauswahl mit den
  Programmnamen des Reglers bekommt;
- die Taste **Nächsten Schaltpunkt vorziehen**, geprüft in
  der App des Herstellers; die Nachlesung nach einer Zonenänderung zeigt sich
  in der Diagnose sechs bis acht Sekunden nach jeder Änderung;
- Messwerte, die stimmig aussehen: das Klima jeder Zone mit
  seinem nächsten Sollwert und Zonenstatus, die Fenstersensoren, der
  Anlagendruck, die Außentemperatur, die Luftfeuchte, Anzeige- und
  Ursachencode, die Boost-Einstellungen, die Abwesenheitstemperatur sowie
  Warmwasser-Betriebsart und -Temperatur. Die acht Heizkörperthermostate
  dieser Anlage erscheinen als eigene Geräte in den richtigen Bereichen, mit
  ihrem Batterie- und Ventilzustand.

Alles andere auf dieser Seite ist **erwartet, ungetestet**: Es ist gebaut und
mit simulierten Daten geprüft, in der Form der beobachteten Antworten des
TC100.2 und konstruierter Reglerdaten, aber noch niemand hat es an einem
echten Regler ausprobiert. Die
Diagnose nennt die oben bestätigten Änderungen für ihre Funktionsgruppe
(`confirmation: partly_confirmed`, `confirmed_functions`,
`confirmed_on: tc100_2`); jede andere Gruppe bleibt bei
`confirmation: unconfirmed`. Eine Bestätigung am TC100.2 bestätigt keinen
CT200. Über Rückmeldungen von Besitzern freue ich mich, am besten mit einem
Diagnose-Download (siehe [Diagnose](diagnostics.de.md)).

| Funktion | Stand |
| --- | --- |
| Zonenwerte, manueller Betrieb/Zeitprogramm, manueller Sollwert | Bestätigt an einem TC100.2 |
| Betriebsart zusammen mit einem Ziel (`heat` mit Ziel, zurück auf `auto`) | Bestätigt an einem TC100.2 |
| Vorübergehender Sollwert und seine Taste zum Aufheben | Bestätigt an einem TC100.2 |
| Nächsten Schaltpunkt vorziehen | Bestätigt an einem TC100.2 |
| Nachlesen der Folgewerte etwa fünf Sekunden nach einer Zonenänderung | In der Diagnose eines TC100.2 gesehen |
| Zonendetails: nächster Sollwert, Zonenstatus, Fenstersensor | Werte sehen an einem TC100.2 stimmig aus |
| Zonendetails: Minuten bis zum nächsten Sollwert, Ventilöffnung, optimierter Start | Erwartet, ungetestet |
| Fenster-offen-Erkennung einer Zone | Aus und ein bestätigt an einem TC100.2 |
| Fenster-offen-Erkennung des Systems, ihre Dauer und Temperatur | Erwartet, ungetestet |
| Abwesenheitsmodus | Ein und aus bestätigt an einem TC100.2, auch das abgelehnte Zonenziel, solange er an ist; die Abwesenheitstemperatur sieht stimmig aus |
| Zonensperren bei Standby, Zonen- oder Kommunikationsfehler | Erwartet, ungetestet |
| Programmauswahl | Bestätigt an einem TC100.2, mit den Programmnamen auf jeder Zone |
| Schaltpunkte bearbeiten | Erwartet, ungetestet; die Programmform eines TC100.2 (mit `name`, Tagesprogramme ohne Wochentag) wird angenommen |
| Abwesenheitskalender | Anlegen und Löschen einer eintägigen Abwesenheit bestätigt an einem TC100.2; ein Ereignis ändern und Sondertage erwartet, ungetestet |
| Boost | Ein und aus bestätigt an einem TC100.2; die Werte der Boost-Einstellungen sehen stimmig aus |
| Kaminfunktion | Erwartet, ungetestet |
| Warmwasser | Ändern der Betriebsart (`ownprogram`, `high`) bestätigt an einem TC100.2; Betriebsart und Temperatur sehen stimmig aus; die übrigen Warmwasser-Einstellungen erwartet, ungetestet |
| Einstellungen des Heizkreises | Erwartet, ungetestet |
| Systemwerte | Anzeige- und Ursachencode, Anlagendruck, Luftfeuchte und Außentemperatur sehen an einem TC100.2 stimmig aus |
| Störungs- und Wartungssensoren | Erwartet, ungetestet |
| Energiehistorie in den Statistiken | Erwartet, ungetestet |
| Funkgeräte | Geräte, Bereiche, Batterie- und Ventilzustand sehen an einem TC100.2 stimmig aus |
| Einstellungen der Funkgeräte | Erwartet, ungetestet |

### Wie Änderungen geschrieben werden

Jede Änderung nimmt denselben Weg: Die Integration liest den aktuellen Wert
und seine Grenzen erneut, lehnt einen Wert außerhalb davon vor dem Senden ab,
sendet die Änderung genau einmal und liest sie nach 1, 2, 4 und 8 Sekunden
zurück. Ein Raumregler übernimmt eine Änderung mit Verzögerung. Hat er die
Änderung bis dahin nicht bestätigt, sagt eine Meldung, dass die Änderung
gesendet, aber noch nicht bestätigt ist; eine spätere reguläre Lesung, die
sie zeigt, gilt als Bestätigung. Eine Änderung wird nie von selbst erneut
gesendet.

„Erneut lesen“ heißt bei jeder Raumregler-Einstellung eine Anfrage an den
Regler unmittelbar vor der Änderung, auch wenn der letzte Abruf erst wenige
Minuten alt ist. Ein geänderter Wert hält die Änderung nicht auf; eine
Einstellung, die jetzt nicht verfügbar ist oder nicht genutzt wird, wird
abgelehnt, und die Entität zeigt sofort den neuen Zustand. Schlägt dieses
Lesen fehl, wird nichts gesendet, und die letzte Lesung bleibt.

Der Regler kennzeichnet jede Einstellung als genutzt und verfügbar:

- **Nicht verfügbar (ob genutzt oder nicht):** Die Einstellung bekommt kein
  Bedienelement; eine bestehende Entität wird nicht verfügbar.
- **Verfügbar, aber nicht genutzt:** Das Bedienelement bleibt mit seinem Wert
  sichtbar, aber eine Änderung wird abgelehnt, bevor etwas gesendet wird, so
  wie die Apps EasyControl und MyMode eine solche Einstellung sperren. Eine
  Meldung nennt die Einstellung (Abwesenheitsmodus, Fenster-offen-Erkennung,
  Warmwasser, ein Funkgerät oder eine andere Einstellung). Ein Beispiel ist
  die Fenster-offen-Erkennung einer Zone, die der Regler gerade nicht nutzt.
- **Einstellungen des Heizkreises:** Sie hängen nicht von „genutzt“ ab: Eine
  Einstellung, die nicht genutzt wird, bleibt änderbar, und eine, die genutzt,
  aber nicht verfügbar ist, bleibt sichtbar und wird mit einer Meldung
  gesperrt, die den Heizkreis nennt. Ausnahmen sind der Saisonbetrieb und die
  Sollwertoptimierung: Sie folgen den beiden Regeln oben, eine Einstellung,
  die nicht verfügbar ist, hat also kein Bedienelement, und eine, die nicht
  genutzt wird, bleibt sichtbar und lehnt eine Änderung ungesendet ab. Die
  Heizbetriebsart einer Zone behält ihre eigene Regel (gesperrt, zum Beispiel
  während die Anlage kühlt).

Messwerte sind von diesen Kennzeichen nicht betroffen. All das ist erwartet,
ungetestet: Welche Einstellungen ein echter Regler wann als nicht genutzt
kennzeichnet, muss noch bestätigt werden.

Bleibt eine Änderung unbestätigt, wird ihr Wert mit dem nächsten regulären
Zyklus (innerhalb einer Minute) erneut gelesen statt mit seiner eigenen,
langsameren Gruppe, sodass das Ziel-Bedienelement einer Zone schnell wieder da
ist. Beendet der Regler einen ersetzten vorübergehenden Sollwert sofort,
bleibt seine Lesung 0 gültig und wird angezeigt.

Eine bestätigte Änderung einer Zone (ihres Ziels, des vorübergehenden
Sollwerts, der Betriebsart, des Programms oder der Fenster-offen-Erkennung)
ändert auch Werte, die der Regler daraus ableitet: den aktiven Sollwert, den
Zonenstatus, den nächsten Sollwert, die Minuten bis dahin und die Zonenliste.
Sie werden einmal etwa fünf Sekunden nach der Änderung gelesen, statt erst mit
dem nächsten regulären Zyklus etwa eine Minute später. Mehrere Änderungen
hintereinander teilen sich diese eine Lesung, die der letzten von ihnen folgt.
Sie läuft als Teil eines regulären Zyklus, deshalb hält eine Pause nach einem
Anfragelimit oder die Schutzpause sie zurück, bis die Cloud wieder gelesen
werden kann; nichts wird erneut geschrieben. *Erwartet, ungetestet:* ob ein
Regler die neuen Werte nach fünf Sekunden übernommen hat; wenn nicht, zeigt
sie der nächste reguläre Zyklus.

Beim Boost muss nur noch so sein wie angezeigt, wovon eine Änderung abhängt:
die Betriebsart und die Räume. Sonst wird die Änderung mit der Meldung
abgelehnt, dass sich der Boost am Regler geändert hat.

### Zonen

Jede Zone, die eine Heizbetriebsart und eine Raumtemperatur meldet, bekommt
eine Klimaentität. Sie bleibt verfügbar, solange die Betriebsart gültig ist;
nutzt der Regler die Raumtemperatur gerade nicht, ist die aktuelle Temperatur
unbekannt, und die Zone lässt sich trotzdem bedienen.

- `heat` ist der manuelle Betrieb, `auto` das Zeitprogramm. Raumregler haben
  keine Betriebsart Aus. *Bestätigt an einem TC100.2.*
- Im manuellen Betrieb ändert ein neues Ziel den manuellen Sollwert.
  *Bestätigt an einem TC100.2.*
- **Vorübergehender Sollwert.** Im Zeitprogramm setzt ein neues Ziel einen
  vorübergehenden Sollwert. Er gilt nur bis zum nächsten Schaltpunkt des
  Zeitprogramms; das Attribut `override_until_next_switch_point` sagt das.
  Er muss mindestens so hoch sein wie der niedrigste manuelle Sollwert der
  Zone. Beendet der Regler ihn sofort, zum Beispiel weil ein Schaltpunkt
  erreicht wurde, sagt das eine eigene Meldung. *Bestätigt an einem TC100.2*;
  der Fall eines Sollwerts, den der Regler sofort beendet, ist erwartet,
  ungetestet. Wie jede Raumregler-Einstellung folgt der vorübergehende
  Sollwert den Kennzeichen „genutzt“ und „verfügbar“: Als nicht genutzt
  gemeldet, wird eine Änderung ungesendet abgelehnt; als nicht verfügbar
  gemeldet, nimmt die Zone im Zeitprogramm kein Ziel an. *Erwartet,
  ungetestet:* Der TC100.2 sendet für ihn keine solchen Kennzeichen, deshalb
  ist nicht bekannt, ob ein Regler ihn im Zeitprogramm als nicht genutzt
  meldet. Wird ein vorübergehender Sollwert mit der Meldung abgelehnt, dass
  der Regler ihn nicht nutzt, freue ich mich über eine Rückmeldung mit einem
  Diagnose-Download.
- **Vorübergehenden Sollwert aufheben.** Eine Taste je Zone beendet einen
  aktiven vorübergehenden Sollwert, während die Zone ihrem Zeitprogramm folgt.
  *Bestätigt an einem TC100.2.*
- **Nächsten Schaltpunkt vorziehen** *(bestätigt an einem TC100.2)*. Eine
  Taste je Zone, die ihren nächsten Sollwert meldet, setzt den vorübergehenden
  Sollwert auf diesen nächsten Sollwert, sodass die Zone jetzt aufheizt oder
  absenkt statt erst am nächsten Schaltpunkt. Das gilt bis zu diesem
  Schaltpunkt. Die Taste ist nur verfügbar, solange die Zone ihrem
  Zeitprogramm folgt und einen nächsten Sollwert meldet, den der
  vorübergehende Sollwert annehmen kann (nicht „keiner“, innerhalb seiner
  Grenzen und Schritte, mindestens der niedrigste manuelle Sollwert).
  Betriebsart und nächster Sollwert werden unmittelbar vor der Änderung
  erneut gelesen; hat sich der nächste Sollwert seit der letzten Lesung am
  Regler geändert, wird nichts gesendet. Das Attribut
  `next_setpoint_advanced` (an der Taste und, solange ein vorübergehender
  Sollwert aktiv ist, am Zonen-Klima) ist `true`, solange der vorübergehende
  Sollwert dem nächsten Sollwert entspricht. Die Taste zum Aufheben beendet
  ihn vorzeitig.
- Eine Betriebsart zusammen mit einer Temperatur ändert zuerst die
  Betriebsart und das Ziel erst, nachdem der Regler die Betriebsart bestätigt
  hat. *Bestätigt an einem TC100.2.*
- **Gesperrte Zonen:** Solange der Abwesenheitsmodus aktiv ist, wird ein
  neues Ziel oder das Aufheben des vorübergehenden Sollwerts mit einer Meldung
  abgelehnt, die den Abwesenheitsmodus nennt; die Betriebsart lässt sich
  weiterhin ändern. *Das abgelehnte Ziel ist an einem TC100.2 bestätigt, der
  Rest erwartet, ungetestet.* Eine Zone, die der Regler mit einem Zonen- oder
  Kommunikationsfehler oder im Standby meldet, nimmt überhaupt keine Änderung
  ihrer Betriebsart oder ihres Ziels an; im Standby ist ihre Aktion `off`.
  Das gilt auch für die eigene Auswahl der Betriebsart und die Zahl des
  manuellen Sollwerts der Zone. In diesen Fällen wird nichts gesendet. Das
  Attribut `control_lock` nennt die Sperre (`away`, `standby`,
  `unreachable`) und `away_mode` den Zustand des Abwesenheitsmodus.
- **Angezeigtes Ziel (erwartet, ungetestet):** Das Attribut
  `active_setpoint` ist der Sollwert, den der Regler anwendet. Solange die
  Zone gesperrt ist, ein Fenster offen hat oder ein Boost läuft, ist das
  angezeigte Ziel dieser aktive Sollwert; sonst ist es der gerade gesetzte
  manuelle oder vorübergehende Sollwert. Bleibt eine Änderung unbestätigt,
  behält die Zone ihr Ziel-Bedienelement und dessen Grenzen, bis der Wert
  innerhalb einer Minute erneut gelesen ist; eine weitere Änderung wartet auf
  diese Lesung.
- **Zonendetails:** Sensoren für den nächsten Sollwert, die Minuten bis dahin
  und den Zonenstatus (Leerlauf, Wärmeanforderung, Zonenfehler,
  Kommunikationsfehler oder -warnung, Batterie schwach); die Aktion der
  Klimaentität folgt dem Status (Wärmeanforderung heizen, Leerlauf Leerlauf).
  Bei schwacher Batterie oder einer Kommunikationswarnung heizt die Zone
  weiter: Die Aktion ist heizen, solange das Ventil offen
  ist oder der aktive Sollwert über der Raumtemperatur liegt, sonst Leerlauf,
  und ohne diese Werte bleibt die letzte Aktion. Dazu die
  Ventilöffnung und der optimierte Start mit seiner Aufheizrate (standardmäßig
  deaktiviert) sowie ein Binärsensor **Fenster offen**. Der Fenstersensor folgt
  der Sonderfunktion, die die Zonenliste für die Zone meldet
  (`window_open`); nur wo die Liste nichts dazu sagt (ein älterer Regler oder
  eine andere Funktion wie ein Boost), liest er den Fensterstatus der Zone,
  dessen Werte `open` und `closed` eine Annahme sind. Solange die
  Fenster-offen-Erkennung einer Zone ausgeschaltet ist, meldet die Zone ihren
  Fensterstatus als „nicht verwendet“. Die Zonenliste wird dafür alle fünf
  Minuten gelesen. *Nächster Sollwert, Zonenstatus und Fenstersensor sehen an
  einem TC100.2 stimmig aus; die übrigen Details sind erwartet, ungetestet.*
- **Fenster-offen-Erkennung:** ein Schalter je Zone und einer für das System
  sowie Dauer und Temperatur der Fenster-offen-Erkennung des Systems, wo der
  Regler das Schreiben erlaubt (die Einstellungen des Systems standardmäßig
  aktiviert). Ein Schalter zeigt `on` oder `true` als ein und `off` oder
  `false` als aus (jeden anderen Wert als nicht verfügbar) und schreibt immer
  `on` oder `off`; ein zurückgelesenes `true` oder `false` bestätigt die
  Änderung. Ein Zonenschalter wird abgelehnt,
  solange der Regler die Fenster-offen-Erkennung des Systems nicht anbietet
  (nicht verfügbar). *Aus- und Einschalten der Erkennung einer Zone ist an
  einem TC100.2 bestätigt; die Einstellungen des Systems sind erwartet,
  ungetestet.*

- **Fehlende Grenzen** (*erwartet, ungetestet*): Meldet der Regler für den
  manuellen Sollwert einer Zone keine Grenzen, gelten 5 bis 30 °C in Schritten
  von 0,5, wie in der App; der vorübergehende Sollwert zählt vom niedrigsten
  manuellen Sollwert bis 30 °C. Eine in °F gemeldete Zone bekommt weiterhin
  kein Ziel.
- **Raumname und Raumsymbol** (*erwartet, an keiner echten Anlage
  getestet*): je Zone eine Text-Entität für den Raumnamen und eine Auswahl für
  das Raumsymbol, standardmäßig deaktivierte Konfigurations-Entitäten, nur wo
  der Regler sie als schreibbar meldet. Der Name wird wie in der App in Base64
  gesendet (1 bis 32 Bytes Text) und durch dekodiertes Zurücklesen bestätigt;
  ein inzwischen am Regler geänderter Name wird nicht überschrieben. Das
  Symbol bietet die Werte an, die der Regler auflistet, sonst die 14 Raumarten
  der App; ein unbekanntes aktuelles Symbol wird gezeigt und nie gesendet. Das
  Symbol ist außerdem eine deaktivierte Anzeige. Bei einem kurzen
  Cloud-Aussetzer bleibt der Raumname angezeigt und lehnt eine Änderung ohne
  Senden ab; er wird nicht verfügbar, sobald der Ausfall länger als dieses
  Halten dauert. Raumnamen sind deine eigenen Daten: Sie bleiben aus der
  Diagnose heraus.

Ein Raumregler mit Zonen-Klimaentitäten bekommt nicht zusätzlich eine
Klimaentität für seinen Heizkreis.

### Programme (Heizprogramme)

- **Programmauswahl.** *(Bestätigt an einem TC100.2: ein Programm wechseln
  und zurück, die Auswahl auf jeder Zone mit den Programmnamen des Reglers.)*
  Eine Auswahl je Zone wählt das Programm der Zone. Ihre Optionen sind die
  Programmnummern, damit Automationen weiter funktionieren, wenn ein Programm
  umbenannt wird; die Namen stehen in den Attributen `program_names` und
  `program_name`. Das Ändern des Programms schaltet die Zone nicht auf das
  Zeitprogramm. Die Option `0` („Kein Programm“) löst eine Zone von ihrem
  Heizprogramm, wie in der App, auch wo der Regler keinen niedrigsten Wert
  meldet (nur ein ausdrücklicher niedrigster Wert über 0 lässt sie weg); eine
  Zone, die schon 0 meldet, zeigt diese
  Option statt eines unbekannten Zustands *(erwartet, ungetestet)*. Eine
  Auswahl und ein geänderter Schaltpunkt werden wie jede andere Änderung
  zurückgelesen (1, 2, 4 und 8 Sekunden); hat der Regler sie bis dahin nicht
  bestätigt, sagt die Meldung, dass die Änderung gesendet, aber noch nicht
  bestätigt ist. Auf einer großen Anlage wird die Programmliste zusammen mit
  den Zonen gelesen und erneut gesucht, wenn sie fehlt.
- **Schaltpunkte bearbeiten.** *(Erwartet, ungetestet.)* Unter
  **Konfigurieren → Zeitprogramme Raumregler** kannst du Uhrzeit und
  Temperatur eines vorhandenen Schaltpunkts eines Wochen- oder
  Tagesprogramms ändern, Schaltpunkte hinzufügen und einen oder mehrere auf
  einmal löschen, bis zum leeren Tag, wie in der App; was der Regler an einem
  Tag ohne Schaltpunkte macht, ist nicht bestätigt. Ein Tag lässt sich auf
  andere Tage kopieren (die ganze Woche wird einmal gesendet). Heizprogramme
  lassen sich anlegen, umbenennen, kopieren und löschen, wie in der App;
  Löschen fragt nach und ändert die Zonen nicht, die das Programm nutzen. Das
  wird angeboten, wo der Regler die Programmnamen als schreibbar meldet. Eine
  Änderung betrifft jede Zone, die das Programm nutzt. Zeigt der Editor ein
  Programm nur lesend, nennt die Diagnose den Grund je Programm
  (`rrc_programs.schedules` und `rrc_contract.schedule_issues`, siehe
  [Diagnose](diagnostics.de.md)).

### Abwesenheitsmodus, Abwesenheiten und Sondertage

- Der **Abwesenheitsmodus** ist ein Schalter, die **Abwesenheitstemperatur**
  eine Zahl. *Ein- und Ausschalten des Abwesenheitsmodus ist an einem TC100.2
  bestätigt; der Wert der Abwesenheitstemperatur sieht stimmig aus, ihr
  Ändern ist erwartet, ungetestet.*
- **Abwesenheiten und Sondertage** *(Anlegen und Löschen einer eintägigen
  Abwesenheit an einem TC100.2 bestätigt; alles andere erwartet, ungetestet)*
  erscheinen als Kalender ganzer Tage, in der Zeitzone des Reglers. Dort
  kannst du Abwesenheiten anlegen, ändern und löschen. Sondertage, die wie ein
  anderer Wochentag laufen (zum Beispiel ein Feiertag, der wie Sonntag läuft),
  lassen sich für Raumregler anlegen und ändern, wie in der App, nicht nur
  löschen (erwartet, ungetestet): Im Kalender behält ein solcher Tag seine
  Art, wenn er verschoben oder umbenannt wird, und unter
  **Konfigurieren → Zeitprogramme Raumregler → Sondertage** wird ein Sondertag
  mit seiner Art angelegt oder geändert (Abwesenheit oder „Wie Montag“ bis
  „Wie Sonntag“; ein neuer beginnt als Abwesenheit, wie in der App), vorher
  und nachher gezeigt und einmal gesendet. Ein Name hat höchstens 32 Byte
  (weniger Zeichen mit Umlauten oder Emoji), Ereignisse dürfen sich nicht
  überschneiden, auch nicht an ihrem ersten oder letzten Tag, und das Ende
  darf nicht in der Vergangenheit liegen. Eine Überschneidung wird im
  Formular des Sondertags gezeigt, wo sich die Tage korrigieren lassen; eine,
  die erst beim Senden auffällt, führt zu diesem Formular zurück. Ereignisse
  liegen zwischen 2016 und 2099. Wiederkehrende Ereignisse, Beschreibungen und
  Orte werden nicht unterstützt.
- Lässt sich eine Ereignisliste kurz nicht lesen (der Regler antwortet
  zeitweise mit 500), bleiben ihre Ereignisse aus der letzten gültigen Lesung
  im Kalender, solange irgendeine Lesung gültig bleibt (drei Abrufintervalle),
  damit eine laufende Abwesenheit in Home Assistant nicht endet. Das Attribut
  `stale` ist in dieser Zeit `true`, und der Kalender lässt sich nicht
  ändern, bis jede Liste wieder gelesen wird.
- Eine Ereignisliste, die der Regler nennt, die beim Start aber keine Antwort
  bekam (zum Beispiel ein vereinzeltes 500), hält die Einrichtung nicht auf.
  Sie gilt nicht als fehlend: Sie wird nach dem Start wie andere fehlende Teile
  erneut gesucht, und bis sie gelesen ist, lässt sich der Kalender nicht
  ändern, weil sich ein Ereignis darin mit einem neuen überschneiden könnte.
  Dasselbe gilt für eine Liste, nach der die Discovery ohne Antwort gefragt
  hat; ein Regler ohne eine der drei Listen zeigt seine Ereignisse deshalb an,
  kann sie aber nicht ändern.
- Eine Änderung der Ereignisse wird einmal gesendet. Ein neues Ereignis wird
  an Name, Daten und Art erkannt, auch wenn der Regler ihm die Nummer eines
  älteren Ereignisses gibt. Eine Änderung braucht nur die Listen, in denen sie
  erscheinen kann; eine andere Liste, die sich kurz nicht lesen lässt, lässt
  sie nicht unbestätigt. Bestätigt der Regler sie nicht rechtzeitig, wird die
  nächste Änderung bis zu zehn Minuten lang abgelehnt, bis die erste
  erscheint, damit ein Ereignis nie doppelt angelegt wird.

### Boost und Kaminfunktion

*Ein- und Ausschalten des Boosts ist an einem TC100.2 bestätigt, und die Werte
der Boost-Einstellungen sehen stimmig aus; alles andere ist erwartet,
ungetestet.*

- **Boost:** ein Schalter, die Boost-Temperatur und die Boost-Dauer. Der
  Schalter schreibt die Boost-Einstellungen des Reglers als Ganzes: Ein Start
  sendet Temperatur, Dauer und Räume zusammen mit „ein“, ein Stopp dasselbe
  mit „aus“. Die Zahlen für Temperatur und Dauer senden allein nichts: Solange
  der Boost aus ist, wird ein neuer Wert behalten (auch über einen Neustart),
  angezeigt und mit dem nächsten Start gesendet; während der Boost läuft, wird
  eine Änderung mit einer eigenen Meldung abgelehnt. Einschalten, während er
  läuft, sendet nichts. *Erwartet, ungetestet:* Ob der Regler auch eine neue
  Temperatur oder Dauer allein annehmen würde, ist nicht bekannt, deshalb
  wird sie nie allein gesendet.
- **Räume eines Boosts:** Sie werden am Regler gewählt. Ein Start heizt nur
  die gewählten Räume, die es noch gibt und die der Regler für den Boost
  erlaubt; ohne einen solchen Raum, oder wenn der Regler keine erlaubten Räume
  nennt, wird der Boost abgelehnt. Ein Boost in einer Form, die die
  Integration nicht vollständig kennt, wird angezeigt, aber nicht geändert.
- **Raum-Boost starten** (Aktion `bosch_buderus_heating.start_room_boost`,
  *erwartet, an keiner echten Anlage getestet*): startet
  den Boost für Räume, die du wählst, mit einer optionalen Dauer in Stunden
  und Temperatur in °C. Ziel ist der Boost-Schalter, die Räume sind die
  Raum-Klimaentitäten desselben Reglers. Vor dem Senden werden Boost,
  Zonenliste und Grenzen in einer Anfrage erneut gelesen. Ein Raum, den der
  Regler für den Boost nicht zulässt, ein laufender Boost (stoppe ihn zuerst)
  und ein Wert außerhalb der Grenzen werden abgelehnt, und nichts wird
  gesendet. Die Grenzen sind die, die der Regler meldet; ohne sie nimmt die
  Aktion 1 bis 8 Stunden und 5 bis 30 °C in Schritten von 0,5 an. Ohne Dauer
  läuft der Boost 8 Stunden, wo die Grenzen das erlauben, sonst mit der Dauer
  des Reglers; ohne Temperatur verwendet er die Boost-Temperatur des Reglers.
  Der Boost wird einmal als Ganzes gesendet und zurückgelesen. Lehnt der
  Regler die Räume ab (HTTP 400), nennt die Meldung sie, und der Boost wird
  mit dem nächsten Zyklus erneut gelesen. `validate_only: true` prüft nur
  und antwortet. Die Antwort nennt die Räume, die Dauer, die Temperatur und
  `confirmed`. Die Werte, die die Boost-Zahlen behalten, verwendet die Aktion
  nicht. Bei mehreren Boost-Schaltern werden zuerst die
  Räume jedes Reglers geprüft; ein Raum eines anderen Reglers beendet die
  Aktion, bevor ein Boost startet. Beispiel:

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
- **Kaminfunktion:** ein Schalter, standardmäßig aktiviert.

### Warmwasser

*Das Ändern der Betriebsart (`ownprogram` → `high` → `ownprogram`) ist an
einem TC100.2 bestätigt, und die Werte von Betriebsart und Temperatur sehen
stimmig aus; alles andere ist erwartet, ungetestet.*

- Die Betriebsart als Auswahl und als Warmwasserbereiter-Entität. Ein Regler,
  der seine Betriebsarten auflistet, bietet genau diese an. Einer, der keine
  auflistet, bietet Aus, Komfort und Eigenes Programm an; solange er eine der
  Eco-Stufen meldet (Eco oder Eco+, die Stufen einer Wärmepumpe), bietet er
  auch diese beiden an. Meldet der Regler als Wärmeerzeuger allein eine
  Wärmepumpe (`/heatSources/type`), werden immer alle fünf Betriebsarten
  angeboten, sodass Eco nach Komfort wieder wählbar ist. Eine Hybridanlage
  zählt hier wie ein Kessel: Aus, Komfort und Eigenes
  Programm, dazu die Eco-Stufen, solange der Regler eine davon meldet. Auf
  diesen Anlagen wird eine Eco-Stufe, nachdem du von ihr weggeschaltet hast,
  erst wieder angeboten, wenn der Regler sie meldet. Ein Regler, der eine
  leere Liste von Betriebsarten sendet, behält die Betriebsart nur als
  Anzeige, damit nichts geraten wird; die Diagnose zählt solche Listen
  (`operation_mode_options_empty`). Beide Fälle sind erwartet, ungetestet.
  Meldet der Regler die Warmwasser-Betriebsart als nicht verfügbar, gibt es
  keine Warmwasserbereiter-Entität.
- Der Warmwasser-Sollwert (`temperatureLevels/high`) als Zahl, benannt
  **Warmwasser-Sollwert**, getrennt von der gemessenen Warmwassertemperatur
  daneben. Seine Entitäts-ID folgt diesem Namen
  (`number.…_hot_water_setpoint`); eine Entitäts-ID oder ein Name, den du
  selbst gesetzt hast, bleibt. Er folgt der Schrittweite, die der Regler
  meldet; ohne Angabe nimmt er Schritte von 0,5 °C ab
  seinem Minimum (erwartet, ungetestet). Über 60 °C folgt einer bestätigten
  Änderung ein Hinweis auf die Verbrühungsgefahr.
- **Extra-Warmwasser:** ein Schalter und seine Dauer in Minuten. Der Schalter
  schaltet nicht ein, solange die Dauer 0 ist; stelle zuerst die Dauer ein.
  In **Anlage bedienen** wird die Dauer vor dem Schalter geschrieben.
- **Thermische Desinfektion:** ein Schalter, der Wochentag, die Startzeit (in
  Fünf-Minuten-Schritten, sofern der Regler keine andere Schrittweite meldet)
  und das Ergebnis des letzten Laufs. Schalter, Tag und Startzeit sind
  bei neuen Installationen standardmäßig aktiviert, wo der
  Regler sie als schreibbar meldet (ein als nicht schreibbar gemeldetes
  Bedienelement wird nicht angelegt); vorhandene Entitäten behalten ihren
  Zustand. Das Ausschalten der Desinfektion schreibt sofort und zeigt danach
  einen dauerhaften Hinweis, dass sie das Warmwasser vor Legionellen schützt;
  das Einschalten entfernt den Hinweis. Ohne eine Liste von Tagen vom Regler
  wird „täglich“ nur bei einer reinen Wärmepumpe angeboten oder solange der
  Regler es meldet. Der Sensor der Startzeit (standardmäßig deaktiviert)
  zeigt sie als Uhrzeit („03:30“), mit dem Attribut
  `minutes_after_midnight`. Erwartet, ungetestet.
- **Aktuelle Warmwasser-Programmstufe** (standardmäßig deaktiviert): die
  Stufe des Warmwasserprogramms in diesem Moment, berechnet aus seinen
  Schaltpunkten und der Uhr des Reglers. Sie zeigt die Stufen so, wie das
  Programm sie nennt; bei einem Kessel können Eco und Eco+ aus bedeuten. Die
  Uhr wird als `/gateway/DateTime` oder als
  `/gateway/dateTime` gelesen, je nachdem, was das Gateway meldet.
- **Warmwasser am Gerät:** Meldet der Regler mit der Warmwasser-Betriebsart,
  dass Warmwasser am Gerät ausgeschaltet oder auf ECO gestellt ist (ein kurzer
  Zustandstext: off, eco, intelli oder comfort; ein anderer Text zeigt
  unbekannt), zeigt der Warmwasserbereiter das im Attribut
  `appliance_hot_water_state`, und ein Diagnosesensor (standardmäßig
  deaktiviert) zeigt es ebenfalls. Der Sensor erscheint, sobald der Regler
  einen solchen Zustand gemeldet hat. Er sperrt keine Betriebsart.
  *Erwartet, ungetestet.*

Jede Warmwasser-Entität folgt den Kennzeichen „genutzt“ und „verfügbar“ ihres
eigenen Werts. Anders als in den Apps EasyControl und MyMode blendet das
gemeldete Warmwassersystem die übrigen Warmwasser-Entitäten nicht aus; noch
ist kein Regler bekannt, der Warmwasserwerte meldet, ohne Warmwasser zu
haben.

### Heizkreis

*Erwartet, ungetestet.*

- Sommer-/Winterumschaltung nach Außentemperatur (aus oder automatisch) mit
  ihrer Heizgrenze, standardmäßig aktiviert, und
  Nachtabsenkung nach Außentemperatur (aus oder automatisch) mit ihrer
  Schwelle, standardmäßig deaktiviert.
- Der Saisonbetrieb, nur wenn der Regler mindestens zwei Betriebsarten
  anbietet und seine aktuelle darunter meldet, und die Sollwertoptimierung.
  Beide sind alltägliche Einstellungen und standardmäßig aktiviert. Die
  Sollwertoptimierung ist ein Schalter für die Werte `on` und `off`; ein
  Regler, der stattdessen `true` oder `false` meldet, zeigt den Wert ohne
  Schalter.
- Ein Sensor für die Betriebssaison (Heizen, Kühlen, Leerlauf).
- **Leistungsanforderung** (in %) und **Vorlauf-Sollwert** (in °C) des
  Heizkreises, standardmäßig aktiviert, und die
  **Auslegungs-Außentemperatur** (in °C) als Diagnosesensor, standardmäßig
  deaktiviert. Bei einer vor 0.9.3 eingerichteten Installation waren das
  deaktivierte Diagnosesensoren mit
  technischen Namen; sie behalten ihre Entitäts-IDs, und beim Update werden
  die ersten beiden aktiviert, außer du hast sie selbst deaktiviert. Ein Wert
  in einer anderen Einheit wird nicht angezeigt (keine Umrechnung). Es sind
  nur Anzeigen.
- **Für Fachkundige, standardmäßig deaktiviert:** die Heizkurve (Fußpunkt und
  Endpunkt), die minimale und maximale Vorlauftemperatur und der
  Raumeinfluss. Aktiviere sie nur, wenn du diese Einstellungen kennst. Der
  Fußpunkt und die minimale Vorlauftemperatur bleiben höchstens beim Endpunkt
  und bei der maximalen Vorlauftemperatur; vor einer Änderung werden diese
  Grenzen erneut gelesen, und nichts wird gesendet, wenn sich eine davon
  geändert hat. In **Anlage bedienen** lassen sich mehrere Grenzen in einem
  Schritt ändern: Die Reihenfolge der Schreibzugriffe hält sie in der
  richtigen Ordnung, und ein Schritt, der sie verletzen würde, sendet nichts.
- Heizkurve, Vorlaufgrenzen, Raumeinfluss und die Einstellungen für
  Sommer/Winter und Nacht wirken nur bei witterungsgeführter Regelung.
  Solange der Heizkreis eine andere Regelung verwendet (Regelungsart nicht
  `weather`), wird eine Änderung mit einer Meldung abgelehnt, und
  **Anlage bedienen** zeigt diese Einstellungen nicht.
- **Regelungsart** (*erwartet, an keiner echten Anlage getestet*): eine
  Auswahl zwischen witterungsgeführter und raumgeführter Regelung, eine
  standardmäßig deaktivierte Konfigurations-Entität. Sie existiert nur,
  solange der Regler das Blatt als schreibbar meldet und sein aktueller Wert
  einer der beiden ist; ein Heizkreis ohne Wahl (`none`) behält die Anzeige.
  **Sie ändert, wie der Heizkreis geregelt wird.** Ändere sie nur, wenn du
  weißt, was deine Anlage braucht. Eine Änderung liest den Wert erneut, wird
  einmal gesendet und zurückgelesen; nach einem Wechsel zur
  witterungsgeführten Regelung nehmen die Heizkurve und die übrigen
  Einstellungen oben ohne Neustart wieder Änderungen an.
- **Feuchte-Synchronisation Kühlung** (*erwartet, an keiner echten Anlage
  getestet*): ein Schalter über die Zeichenketten `true`/`false`, eine
  standardmäßig aktivierte
  Konfigurations-Entität, nur an einem Regler mit Kühlung, der das Blatt als
  schreibbar auflistet. Ein Regler, der es nicht auflistet, wird nie danach
  gefragt.
- **Installateur-Einstellungen** (*erwartet, an keiner echten Anlage
  getestet*): Die Art des Heizsystems von Heizkreis 1 (Heizkörper,
  Fußbodenheizung, Konvektoren) und die EMS-Schnittstelle (ein oder aus, erst
  ab Regler-Firmware 1.7.1) werden nur unter **Konfigurieren →
  Installateureinstellungen Raumregler** geändert, nie über eine Entität oder
  eine Automation. Der Eintrag erscheint nur, solange der Regler eine davon
  als schreibbar mit bekanntem aktuellem Wert meldet und die Cloud nutzbar
  ist (nach einem Cloud-Ausfall, der länger als sein kurzes Halten dauert,
  fehlt der Eintrag, bis die Cloud wieder antwortet). Der Dialog zeigt den
  aktuellen Wert (bei der Art des Heizsystems auch die aktuellen Werte der
  Heizkurve), dann eine Seite, die die Änderung mit den Namen der Auswahl
  nennt (zum Beispiel „Heizkörper“ zu „Fußbodenheizung“) und eine Bestätigung
  braucht. Der Wert wird direkt vor der einen Anfrage erneut gelesen und muss
  noch der gezeigte sein; die Änderung wird zurückgelesen und nie wiederholt.
  **Eine Änderung der Art des Heizsystems setzt die Einstellungen der
  Heizkurve am Regler zurück**: Nach der Änderung wird jeder Wert der
  Heizkurve erneut gelesen, prüfe sie also. **Ausgeschaltet gibt die
  EMS-Schnittstelle keine Anforderungen mehr an den Wärmeerzeuger weiter**:
  Heizung und Warmwasser können stehen bleiben.
- **Art der Raumregelung** und **Aufheizgeschwindigkeit** (*erwartet, an
  keiner echten Anlage getestet*): je eine Auswahl, eine standardmäßig
  deaktivierte Konfigurations-Entität, nur über die Werte, die der Regler
  auflistet (mindestens zwei), und nur wo er das Blatt als schreibbar meldet.
  Ohne eine solche Liste bleiben sie deaktivierte Anzeigen.
- Eine Einstellung, die der Regler meldet, die aber kein Bedienelement
  bekommt, zum Beispiel weil sie nicht schreibbar ist, nur einen Saisonbetrieb
  hat oder keine Grenzen meldet, wird von ihrem nur lesenden Sensor gezeigt:
  ein standardmäßig aktivierter Diagnosesensor. Solange das
  Bedienelement existiert, bleibt der Sensor ein deaktiviertes Duplikat. Das
  gilt nur für Entitäten, die mit 0.9.0 oder später angelegt wurden; ein
  vorhandener Sensor behält seine Einstellung, und du kannst ihn unter
  **Einstellungen → Geräte & Dienste → Entitäten** aktivieren. Dasselbe gilt
  für die Temperatur der Fenster-offen-Erkennung des Systems.

### System, Störungen und Wartung

*Anzeige- und Ursachencode, Anlagendruck und Luftfeuchte sehen an einem
TC100.2 stimmig aus; alles andere ist erwartet, ungetestet.*

- Sensoren für den Anzeigecode, den Ursachencode, den Anlagendruck (nur mit
  der Einheit bar) und seinen Status sowie die Raumluftfeuchte. Der Text der
  Wartungsanforderung, Luft-, Chip- und Platinentemperatur des Reglers und der
  Stand der Firmware-Aktualisierung sind standardmäßig deaktiviert. Die
  Raumluftfeuchte wird als Wert in % gezeigt und mit den Live-Werten gelesen
  (mindestens jede Minute), wie der Anlagendruck. Eine Komfortbewertung (zu
  trocken, behaglich, zu feucht) wie in EasyControl und MyMode gibt es
  nicht; Luftfeuchte und Raumtemperatur stehen beide für eigene Vorlagen
  bereit.
- **Modulversionen:** Firmwareversion und Build des
  WLAN-Moduls sowie Betriebssystem- und Anwendungsversion des
  HomematicIP-Moduls als standardmäßig deaktivierte Diagnosesensoren; einmal
  gelesen, auch wenn der Regler sie nicht auflistet. Netzwerkname, Adressen
  und MAC-Adresse bleiben ausgeschlossen. *Erwartet, ungetestet.*
- **Weitere Texte:** jeder weitere Text, den der Regler sendet, wird zu einem
  standardmäßig deaktivierten Diagnosesensor, zum Beispiel Display- und
  Gehäusetyp, Region und Lokalisierung, Betriebsart, Uhrtyp und
  Startzeitpunkte, Eco-Anzeige und Eco-Faktoren, der Typ eines Heizkreises
  und seiner Raumregelung sowie der Zustand eines Warmwasserkreises.
  Statische Werte wie die Typen werden einmal gelesen; die anderen einmal
  pro Stunde, solange ihre Sensoren deaktiviert sind, und alle 15 Minuten
  (30 Minuten im cloudschonenden Modus), sobald du einen aktivierst.
  Kennungen, Namen und Netzwerkdaten bleiben ausgeschlossen (in jeder
  Schreibweise; ein Zustand, Modus, Typ oder eine Version bleibt), ebenso ein
  Text, den schon eine andere Entität zeigt. An
  und aus erscheinen übersetzt, jeder andere Text (etwa start oder stop) wie
  gemeldet; in einem Text erscheinen Zeilenumbrüche und Tabulatoren als
  Leerzeichen, Steuerzeichen werden entfernt, und er zeigt höchstens 255
  Zeichen. *Erwartet, ungetestet.*
- **Temperatur-Offset des Reglers** (*erwartet, an keiner echten Anlage
  getestet*): eine Zahl für den eigenen Temperatur-Offset des
  Reglers, eine standardmäßig deaktivierte Konfigurations-Entität, nur
  solange der Regler ihn als schreibbar mit Grenzen in °C oder K meldet. Ein
  Wert außerhalb der Grenzen oder neben der Schrittweite, die der Regler
  meldet, wird ohne Senden abgelehnt; eine Änderung wird zurückgelesen. Der
  Offset ist eine Temperaturdifferenz. Die bisherige Anzeige behält ihre
  Entitäts-ID und bleibt ein deaktivierter Diagnosesensor. Der Offset eines
  Funkgeräts (siehe unten) ist eine eigene Einstellung mit eigenem Namen.
- Binärsensoren **Verriegelnde Störung** (das Gerät ist bis zu einem
  manuellen Reset gesperrt), **Blockierende Störung** (verschwindet von
  selbst), **Wartung fällig** und **Nachfüllen erforderlich**. Das
  Kennzeichen zum Nachfüllen wird einmal je Discovery
  gelesen, auch wenn der Regler es nicht auflistet; ein Regler ohne dieses
  Kennzeichen antwortet mit HTTP 500 und bekommt keinen Sensor. *Erwartet,
  ungetestet.*
- **Heizbetrieb**, **Warmwasserbereitung** und **Heizstab** (Binärsensoren,
  standardmäßig aktiviert), abgeleitet aus den Statussymbolen des Reglers
  (`/gateway/ui/icons`): Heizen und Warmwasser sind nur dann ein oder aus,
  wenn ein Symbol das sagt, sonst unbekannt; der Heizstab ist in jeder
  gültigen Liste ohne sein Symbol aus. Die Liste darf beliebig lang sein (es
  zählen die ersten 64 Einträge); ein Eintrag, der kein Text oder länger als
  32 Zeichen ist, zählt als ein unbekanntes Symbol, und der Rest der Liste
  bleibt gültig. Der Heizsensor nennt die bekannten Symbole in seinem
  Attribut `icons`; ein unbekanntes Symbol wird nur in der Diagnose gezählt. Die Symbole werden mit den Live-Werten gelesen.
  *Erwartet, ungetestet.*
- **Für die Diagnose, standardmäßig deaktiviert (erwartet, ungetestet):**
  - **Anbindung des Wärmeerzeugers**: EMS, OpenTherm, IRTS, Ein/Aus oder
    Wärmeübergabestation, aus der Komponentenliste des Reglers (nur der
    Komponententyp wird gelesen, keine Seriennummer und keine Version). Ohne
    Komponentenliste zeigt der Sensor EMS; solange die Liste nicht gelesen
    ist, ist er nicht verfügbar. Das Attribut `appliance` nennt das Gerät:
    kein Gerät, Wärmepumpe oder EMS, oder die Anbindung.
  - **Busverbindung** (kabelgebunden, kabellos oder keine; `unknown` zeigt
    *Noch nicht eingerichtet*; ein anderer Text, wie er ist).
  - Auf einer Anlage mit einem beliebigen Hybrid-Wärmeerzeugertyp (`Hybrid`,
    `Hybrid_Gas` oder `Hybrid_Oil`, in jeder Groß- und Kleinschreibung):
    **Kompressorstatus (Hybrid)** (ein anderer Status zeigt sich, wie er ist,
    nie als OK), **Maximale Vorlauftemperatur (Hybrid)** (in °C; ein Wert
    ohne Einheit zählt als °C, eine andere Einheit ergibt keinen Wert) und
    **Smart-Grid-Modus** (gesperrt, normal, bevorzugt, erzwungen; eine andere
    Zahl zeigt unbekannt). Andere Anlagen lesen diese Werte nie.
  - **Modulation des Wärmeerzeugers** (in %) und **Eco-Wert des
    Wärmeerzeugers** (ohne Einheit; der Regler meldet keine) aus der
    Modulationsliste des Reglers (`/heatSources/modulation`), mit den
    Live-Werten gelesen. Ein Eintrag, der keine Zahl ist, oder eine Modulation
    außerhalb von 0 bis 100 % zeigt unbekannt, nie 0. Ein Regler ohne diese
    Liste wird stattdessen nach seiner aktuellen Modulation gefragt
    (`/heatSources/actualModulation`), die dann wie bei anderen Gateways als
    **Aktuelle Modulation** erscheint.
  - **Wärmeerzeuger verbunden**: ein Binärsensor und ein Schalter
    (*erwartet, an keiner echten Anlage getestet*; eine standardmäßig
    deaktivierte Konfigurations-Entität), wo der Regler das Blatt als
    schreibbar mit genau `true`/`false` meldet und die Einstellung nicht als
    unbenutzt oder nicht verfügbar kennzeichnet. **Aus bedeutet, dass der
    Regler ohne Wärmeerzeuger läuft** (nur Stromversorgung): Er gibt dann keine
    Heiz- oder Warmwasseranforderungen mehr weiter. Eine Änderung wird einmal
    gesendet, zurückgelesen und nie wiederholt.
- **Störungstexte:** Störungen von Funkgeräten bekommen eigene Texte
  (Verbindung verloren, Batterie schwach, Ventiladaption steht aus, Ventil zu
  schwergängig, Stellweg des Ventils zu groß oder zu klein, Ventil in einer
  Fehlstellung), andere Störungen von Funkgeräten den Text „Störung eines
  Funkgeräts (Code …)“. Ursachencodes für einen zu niedrigen Wasserdruck
  lauten „Wasserdruck zu niedrig“.
- **Störungszeiten:** Eine Zeit, die der Regler ohne Zeitzone sendet, wird als
  Ortszeit in der Zeitzone von Home Assistant gelesen, so wie der Regler sie
  zeigt; eine Zeit mit Zeitzone behält diese. *Erwartet, ungetestet.*
- **Wartungsmeldungen:** Eine Meldung mit der numerischen Klasse 18 oder 20
  gilt auf jedem Gateway als Wartung, nicht als Störung. Unter
  **Konfigurieren → Benachrichtigungen** zeigt eine Option, standardmäßig
  aus, auch Warnungen und Wartung in der Glocken-Benachrichtigung. Siehe
  [Störungen](faults.de.md).
- **Anzeigeebenen:** Nur eine Meldung auf der Anzeigeebene 8 des Nutzers kann
  „Anlagenstörung“ einschalten und in der Glocke erscheinen. Eine Meldung, die
  der Regler für Fachleute oder Installateure kennzeichnet (Anzeigeebene 0, 2
  oder 4), und eine ohne Anzeigeebene oder mit einer anderen bleibt unter
  „Aktive Meldungen“ als Information aufgeführt. Eine Meldung ohne brauchbare
  Klasse zählt auf Anzeigeebene 8 als Störung, sonst als Information. Siehe
  [Anzeigeebenen auf Raumreglern](faults.de.md#anzeigeebenen-bei-raumreglern).

### Weitere Einstellungen und Messwerte

*Erwartet, an einer echten Anlage ungetestet: Die Namen der Blätter und die
JSON-Typen wurden an einem TC100.2 gesehen, nichts wurde geschaltet oder mit
der App verglichen.*

- **Auto-Abwesenheit** und **Benachrichtigungslicht** sind Schalter über die
  Zeichenketten `true`/`false`, standardmäßig aktiviert.
  Es gibt sie nur, solange der Regler das Blatt als schreibbar mit diesen
  beiden Werten anbietet; eine Anlage, die ein anderes Format meldet, bekommt
  keinen Schalter. Die Liste der Benutzer der Auto-Abwesenheit wird nie
  gelesen, ebenso wenig Name, Telefonnummer, E-Mail-Adresse, Anschrift oder
  Standort eines Benutzers.
- **Nutzer 1 abwesend**, **Nutzer 2 abwesend** und so weiter: ein Binärsensor
  je Benutzer der Auto-Abwesenheit, ein, solange der Regler den Benutzer als
  abwesend meldet (`true`/`false`, auch in einem Objekt mit dem Feld
  `away`), standardmäßig deaktiviert und nur nach der Nummer des Benutzers
  benannt. Gelesen wird nur der Abwesenheitsstatus jedes Benutzers: Benutzer 1
  einmal je Discovery, jeder weitere, sobald der vorherige geantwortet hat
  (bis 16). Nichts wird geschrieben, das Geofencing der App entscheidet also
  weiter; ein gespeichertes Inventar und die Diagnose behalten keinen Wert
  davon. *Erwartet, ungetestet.*
- Binärsensor **Heimkehr erwartet** (das Heimkehr-Kennzeichen des Reglers)
  und Sensor **Prognose Heimkehr** (der Wert des Reglers in Minuten,
  standardmäßig deaktiviert).
- **Einstellung Präsenzsensor** (der Textwert des Reglers, standardmäßig
  deaktiviert, Diagnose) und ein Schalter **Präsenzsensor** (*erwartet, an
  keiner echten Anlage getestet*; eine standardmäßig deaktivierte
  Konfigurations-Entität), wo der Regler das Blatt als schreibbar meldet: Ein
  schreibt `high`, aus schreibt `disable`, wie die App. Den Schalter gibt es
  nur, wo der Regler beide Werte auflistet oder keine Liste meldet und gerade
  einen der beiden zeigt (in beliebiger Groß- und Kleinschreibung); bei einer
  anderen Stufe (etwa `medium`) ohne Liste gibt es keinen Schalter. Ein
  Lesewert einer anderen Stufe erscheint als aus.
- **Startbildschirm** und **Zeitzone** (*erwartet, an keiner echten Anlage
  getestet*): je eine Auswahl, eine standardmäßig deaktivierte
  Konfigurations-Entität, wo der Regler das Blatt als schreibbar meldet. Der
  Startbildschirm bietet aus, Wetter und Uhr an (die davon, die der Regler
  auflistet); die Zeitzone bietet die IANA-Zeitzonen an (etwa
  `Europe/Berlin`), keinen freien Text. Die Zeitzone ist außerdem ein
  deaktivierter Diagnosesensor.
- **Hydraulischer Abgleich** (*erwartet, an keiner echten Anlage
  getestet*): ein Schalter über die Zeichenketten `true`/`false`, eine
  standardmäßig deaktivierte Konfigurations-Entität, nur solange der Regler
  das Blatt als schreibbar mit einem dieser Werte meldet. Der Schalter
  **wirkt auf jedes Ventil der Anlage**, und eine falsche Einstellung zeigt
  sich unter Umständen erst viel später; es gibt keinen zusätzlichen
  Bestätigungsschritt. Eine Änderung liest den Wert erneut, wird einmal
  gesendet und zurückgelesen. Der Binärsensor **Hydraulischer Abgleich**
  (standardmäßig deaktiviert, Diagnose) gibt es ebenfalls.
- **Lesewerte mit `true`/`false`:** Der Lesewert jeder
  Einstellung, die der Regler mit den Zeichenketten `true`/`false` meldet,
  zeigt ein oder aus, wie ein Schalter: Kindersicherung, Repeater-Funktion,
  Abwesenheitsmodus, Kaminfunktion, Auto-Abwesenheit, Benachrichtigungslicht,
  Hydraulischer Abgleich und Feuchte-Synchronisation Kühlung, der
  Flüstermodus und die Ventilkalibrierung. Vor 0.9.3 zeigten
  Kindersicherung, Abwesenheitsmodus und Flüstermodus den Rohwert;
  Automationen, die sie mit `true` oder `false` vergleichen, brauchen `on`
  oder `off`.
- **Solar-Gesamtertrag** je Solarkreis (kWh, `total_increasing`, nur mit der
  Einheit kWh) und **Warmwassersystem** je Warmwasserkreis (der Text des
  Reglers, standardmäßig deaktiviert, Diagnose).
- Ein Blatt, das der Regler nicht auflistet, als nicht verfügbar meldet oder
  in einer anderen Form meldet, bekommt keine Entität. Die Schreibzugriffe
  folgen den üblichen Regeln: eine Anfrage, Zurücklesen, keine Wiederholung.

### Energiehistorie

*Erwartet, ungetestet.* Die Einheit kWh ist angenommen, an einem echten
Regler aber nicht bestätigt.

Die tägliche Energiehistorie des Reglers wird in die Statistiken von Home
Assistant übernommen, nicht als Entitäten. Die Namen enden auf
„(kWh erwartet)“, um zu zeigen, dass die Einheit nicht bestätigt ist. Sie
umfassen Strom und Wärme von Wärmepumpe, Heizgerät und Elektroheizstab für
Heizen und Warmwasser, die Kühlenergie der Wärmepumpe, den erzeugten
Solarstrom, Gas für Heizen und Warmwasser und die mittlere Außentemperatur
des Tages.

- **Gas immer in kWh:** Gas wird immer in kWh übernommen („Gas Heizen (kWh
  erwartet)“), gleich welche Gaseinheit am Regler gewählt ist (kWh, m³, Liter
  oder MBtu). Die Historie selbst trägt keine Einheit; der Regler rechnet die
  Werte nur für seine eigene Anzeige um. Das ist eine bewusste Ausnahme von
  der Regel, sonst nirgends in der Integration eine Einheit zu raten. Die
  Diagnose zeigt die gewählte Gaseinheit als `gas_unit`. Wirken deine
  Gaswerte falsch, melde sie bitte auf GitHub, mit der Diagnose und dem Wert,
  den dein Regler oder deine App für denselben Tag zeigt.
- Wähle die Statistiken im Energie-Dashboard selbst aus; dort wird nichts
  automatisch hinzugefügt.
- Den EcoDesign-Export selbst gibt es nicht (nichts wird gestartet oder
  abgebrochen); die Energiehistorie steht bereits in den Statistiken von Home
  Assistant. Sein Status (`/energy/exportStatus`, der Text wie gemeldet) und
  sein Koeffizient (`/energy/exportCoefficient`, eine Zahl ohne Einheit)
  werden wie die anderen Einstellungen der Energieansicht gelesen und als
  standardmäßig deaktivierte Diagnosesensoren **EcoDesign-Exportstatus** und
  **EcoDesign-Exportkoeffizient** gezeigt. *Erwartet, ungetestet.*
- Übernommen werden nur abgeschlossene Tage. Eine erste Übernahme liest jeden
  Tag, den der Regler vorhält, Seite für Seite ab seinem ältesten Tag, mit
  derselben Grenze von acht Anfragen je Lauf; eine lange Historie kann mehr
  als einen Tag dauern. Geänderte Tage werden bis zu 31 Tage zurück neu
  berechnet.
- **Einmaliges erneutes Lesen der ganzen Historie:** Nach einem Update von
  einer Version vor 0.9.3 liest eine bestehende Übernahme die ganze Historie
  noch einmal, neben der Übernahme neuer Tage und innerhalb derselben
  Anfragegrenze. Hat sie den laufenden Tag erreicht, werden alle Summen der
  Statistiken in einem Zug neu geschrieben: So kommen Tage hinzu, die älter
  als die bisherige Grenze von 400 Tagen sind, und die Gaswerte, die vorher
  ausgelassen wurden. Die Statistik-IDs bleiben gleich; jede Summe setzt bei
  der aufgezeichneten Zeile vor dem ältesten Tag des Reglers fort und läuft
  daher nie rückwärts. Bis dahin bleiben die aufgezeichneten Statistiken, wie
  sie sind.
- **Korrekturfaktor für Kesselwerte:** Wo der Regler einen Korrekturfaktor
  meldet (`/energy/offset`, in Prozent), werden die Heizgerät-Wärme und das
  Gas für Heizen und Warmwasser damit multipliziert; Werte von Wärmepumpe,
  Solar und Heizgerät-Strom bleiben unverändert. Kein Wert oder 0 gilt als
  100 %; ein negativer Faktor oder einer außerhalb der gemeldeten Grenzen wird
  nicht angewandt (`offset_invalid` in der Diagnose). Ändert sich der
  angewandte Faktor, wird die ganze Historie erneut gelesen, und alle Summen
  werden mit dem neuen Faktor neu geschrieben, auch für die Tage vor der
  Änderung. Die Werte können dann vom eigenen Export des Reglers abweichen,
  der unkorrigiert bleibt.
- **Stundenwerte:** Bei Reglern ab Firmware 5.3.0, die Stundenwerte für die
  letzten Tage vorhalten, werden abgeschlossene Tage Stunde für Stunde in
  dieselben Statistiken geschrieben. Ein Tag wird nur dann stundenweise
  übernommen, wenn seine Stunden seinen Tageswert ergeben (auf 0,05 kWh
  genau); sonst bleibt er eine Tageszeile. Tages- und Monatssummen bleiben
  gleich. Wird die ganze Historie erneut gelesen (einmal nach dem Update und
  nach einem neuen Korrekturfaktor), werden Tage, die älter als 31 Tage sind,
  je als eine Tageszeile geschrieben, sodass ihre Stundenwerte nicht mehr
  gezeigt werden. Lehnt der Regler die Stundenwerte ab (HTTP 400 oder 404),
  wird erst wieder danach gefragt, wenn sich seine Firmware ändert. Enden die
  Anfragen eines Laufs zwischen zwei Seiten der Stundenwerte, setzt der
  nächste Lauf an der Seite des unfertigen Tages fort; nach der letzten Seite
  beginnt
  der nächste Lauf wieder bei der ersten Seite.
- **Kosten (berechnet):** Für die Strom- und Gaswerte wird neben jedem Wert
  eine Kostenstatistik übernommen, benannt „… Kosten (berechnet)“, mit den im
  Regler hinterlegten Preisen: auf einer Hybridanlage die Energietarife (Öl
  oder Gas je nach Wärmeerzeugertyp), sonst die Strom- und Gaspreise der
  Energieansicht. Die Währung ist die am Regler eingestellte, sonst die von
  Home Assistant. Ein Tag wird bepreist, wenn er übernommen wird, eine
  Preisänderung gilt also ab dem nächsten neuen Tag; eine erste Übernahme
  bepreist alle Tage mit dem aktuellen Preis. Wird die ganze Historie erneut
  gelesen (einmal nach einem Update von einer Version vor 0.9.3 und nach einem
  neuen Korrekturfaktor), behalten die Tage der letzten 31 Tage ihren Preis;
  ältere Tage werden mit dem aktuellen Preis bepreist, ihre aufgezeichneten
  Kosten können sich also ändern. Wurde die Gaseinheit noch nie gelesen,
  beantwortet der Regler sie mit einem Serverfehler und hängt der Gaspreis der
  Energieansicht von ihr ab, wartet die Übernahme auf sie (höchstens einen
  Tag), damit kein Tag ohne seine Gaskosten gespeichert wird; ohne einen
  solchen Preis (kein Gaspreis, oder der Gastarif je kWh einer Hybridanlage)
  wartet nichts. Ebenso wartet nichts bei einem Regler, dessen
  Wärmeerzeugertyp allein eine Wärmepumpe ist: Sie verbrennt kein Gas, auch
  wenn der Regler einen Gaspreis meldet. Nach einem Update von einer Version
  vor 0.9.3 liest der erste Lauf die Gaseinheit erneut, bevor er etwas
  bepreist, außer die vorige Version hatte schon kWh gelesen. Der Gaspreis der
  Energieansicht gilt je Einheit der gewählten Gaseinheit, deshalb werden die
  kWh zuerst umgerechnet (Erdgas oder Flüssiggas je m³, MBtu, Liter); der
  Gastarif einer Hybridanlage ist ein Preis je kWh und wird unverändert
  verwendet. Bei Litern werden die kWh in Liter umgerechnet, bevor der Preis
  angewandt wird; die eigene Ansicht des Reglers multipliziert die kWh direkt
  mit dem Literpreis, was etwa zehnmal höher ausfällt. Eine Öl-Hybridanlage
  wird immer je Liter bepreist. Ohne gültigen Preis gibt es keine
  Kostenstatistik. Ob das Energie-Dashboard eine solche externe
  Kostenstatistik zur Auswahl anbietet, hängt von Home Assistant ab.
- **Umweltenergie (berechnet):** die Wärme der Wärmepumpe abzüglich ihres
  Stroms, für Heizen, Warmwasser, Kühlen und insgesamt („Umweltenergie …
  (berechnet, kWh erwartet)“). Kühlen ist enthalten, und ein Tag, an dem der
  Strom die Wärme übersteigt, zählt negativ, diese Summen können also sinken.
- Jeder Lauf liest ab dem letzten bereits gelesenen Tag erneut, sodass ein
  Tag, der beim Lesen noch lief, später vervollständigt wird. Regler ab
  Firmware 5.3.0 werden nach Datum gefragt (beim ersten Mal ohne Datum),
  ältere nach Eintragsnummer. Ein Regler, der beide Formen ablehnt, wird eine
  Woche später erneut gefragt, in der Form, die zu seiner Firmware passt. Ein
  Tag ohne Eintrag, eine volle Historie, die ihren ältesten Tag verwirft, und
  eine Historie, die neu beginnt, halten die Übernahme nicht auf.
- Ältere Firmware meldet zwei Werte unter anderen Schlüsseln (`eCH`, `eHW`).
  Auf einer Wärmepumpe oder Hybridanlage zählen sie als Strom der Wärmepumpe;
  bei einem Kessel, ohne Wärmeerzeuger oder mit unbekanntem Wärmeerzeugertyp
  zählen sie als Gas (in kWh, wie die anderen Gaswerte). Der Wärmeerzeugertyp
  wird einmal gelesen, nur wenn solche Schlüssel auftauchen; bis er bekannt
  ist, warten diese Tage auf dem Regler. Beantwortet der Regler seinen Typ mit
  einem Serverfehler, warten die Tage, und jeder Lauf liest den Typ erneut,
  bis zu 24 Stunden ab dem ersten Fehler; das Warten geht auch über einen
  Neustart weiter. Erst dann werden die Tage ohne diese beiden Werte
  übernommen, nichts wird angenommen, und der nächste Lauf liest den Typ
  trotzdem erneut. Ein abgelehnter Typ (zum Beispiel HTTP 404) zählt sofort
  als unbekannter Typ.
- Beginnt die Übernahme von vorn, zum Beispiel nachdem die Integration erneut
  hinzugefügt wurde oder ihr gespeicherter Übernahmestand nicht gelesen werden
  konnte, setzen die Statistiken bei ihrem letzten aufgezeichneten Wert fort,
  sodass eine Summe nie rückwärts läuft; die Historie wird dann noch einmal
  gelesen und wie oben beschrieben neu geschrieben.
- Die erste Übernahme läuft 15 Minuten nach dem Start, danach alle drei
  Stunden, mit höchstens acht Anfragen je Lauf, Stundenwerte und das zweite
  Lesen eingeschlossen. Der gemeinsame Transport kann eine davon nach einem
  Serverfehler oder einer Zeitüberschreitung einmal wiederholen.
- Um die Statistiken zu entfernen, lösche sie unter
  **Entwicklerwerkzeuge → Statistiken**.
- Die Statistik-IDs (`bosch_buderus_heating:rrc_<token>_<value>`) und der
  Name des gespeicherten Übernahmestands enthalten ein Kürzel des Gateways,
  nie seine Kennung. Das Kürzel ist ein HMAC-SHA256 der Gateway-ID mit der
  Instanz-ID deines Home Assistant als Schlüssel, sodass sich die ID allein
  aus der Datenbank oder einem Export nicht zurückgewinnen lässt. Es bleibt
  gleich, wenn die Integration erneut hinzugefügt wird und nach einer
  wiederhergestellten Sicherung; auf einer anderen Installation bekommt
  dasselbe Gateway andere Statistik-IDs.

Erwartet, ungetestet: ob die Historie den laufenden Tag aufführt, ob eine
Abfrage nach Datum ab diesem Tag antwortet oder nur für einen Tag mit
Eintrag, was die erste Antwort ohne Datum enthält, welche Wärmeerzeugertypen
die älteren Schlüssel melden, die Form der Stundenwerte, der Korrekturfaktor
und die Preise. Die Übernahme ist so gebaut, dass in jedem dieser Fälle kein
Tag verloren geht.

### Energie-Einstellungen

*Erwartet, an einer echten Anlage ungetestet.* Wo der Regler sie meldet, lese
ich die Einstellungen seiner Energieansicht: Die Discovery fragt sie an ihrem
Ende ab (höchstens zwölf Proben; ein Pfad, der mit einem Serverfehler
beantwortet wird, gilt als fehlend), und sie werden mit den langsamen Werten
aktualisiert. Die Historienpfade (`/energy/history…`, `/energy/export…`)
liest nie die Discovery, nur die Übernahme.

| Pfad | Entität | Standard |
| --- | --- | --- |
| `/energy/electricity/dayAverage` | Sensor „Strom letzte 24 h“ (Energie, Einheit wie gemeldet, sonst kWh) | deaktiviert |
| `/energy/electricity/monthAverage` | Sensor „Strom Tagesmittel 30 Tage“ | deaktiviert |
| `/energy/offset` | Diagnosesensor „Korrekturfaktor Kesselwerte“ (%); außerdem eine Zahl innerhalb der gemeldeten Grenzen, wo der Regler ihn als schreibbar meldet (0 wird nie auf 100 umgeschrieben) | deaktiviert |
| `/energy/gas/unit`, `/energy/gas/type` | Auswahl „Anzeigeeinheit Gas“ (m³, MBtu, kWh, L), „Gasart“ (Erdgas, Flüssiggas) | deaktiviert |
| `/energy/currency` | Auswahl „Währung“ (dekodiert angezeigt; nur Werte, die der Regler auflistet), sonst ein Sensor | deaktiviert |
| `/energy/electricity/price`, `/energy/gas/price` | Zahl „Strompreis“, „Brennstoffpreis“ | deaktiviert |
| `/energy/{electricity,gas,oil}/annualGoal` | Zahl „Jahresziel Strom/Gas/Öl“ | deaktiviert |
| `/system/energyTariff/night/electricity/…` | Schalter „Nachttarif“, Zahl „Preis Nachttarif“, Zeit „Beginn/Ende Nachttarif“ | deaktiviert |

- Welches Gerät die beiden Stromsensoren messen, ist nicht bekannt; sie
  bekommen keine Entität, wenn der Regler sie als nicht verfügbar oder nicht
  genutzt kennzeichnet.
- Eine Einstellung wird nur dann ein Bedienelement, wenn der Regler sie als
  schreibbar meldet (mit ihrer Werteliste oder ihren Grenzen); sonst ist sie
  ein deaktivierter, nur lesender Sensor. Der Schalter für den Nachttarif
  braucht genau zwei aufgelistete Werte, Beginn und Ende brauchen ganze
  Minuten nach Mitternacht. Jede Änderung liest den Wert zuerst erneut, wird
  einmal gesendet und zurückgelesen, ohne Wiederholung.
- Die Gaseinheit ändert nur, wie der Regler Gas anzeigt und wie die Kosten
  umgerechnet werden; die Historie wird in jedem Fall in kWh übernommen.
- Der Nachttarif wird nur abgefragt, wo `/system` `energyTariff` auflistet
  (Hybridanlagen). Auf einer Hybridanlage kann er beeinflussen, welche Energie
  der Regler für seine Kosten bevorzugt.

### Funkgeräte

Jedes Funkgerät in der Geräteliste des Reglers wird ein eigenes Gerät unter
dem Regler, mit seiner Zone als vorgeschlagenem Bereich. Ein neues Gerät
bekommt den Namen, den sein Listeneintrag trägt (den in der
App vergebenen Namen, in Base64 gesendet wie die Zonennamen); ohne Namen wird
es nach seinem Typ und seiner Listen-ID benannt (zum Beispiel
„Heizkörperthermostat 2“). Ein von einer Version vor 0.9.3 angelegtes Gerät
behält seinen Namen und seine Entitäts-IDs. *Auf einem TC100.2 erscheinen die acht
Heizkörperthermostate als eigene Geräte in den richtigen Bereichen, und ihr
Batterie- und Ventilzustand sieht stimmig aus.*

- **Gelesen (sonst erwartet, ungetestet):** „Batterie schwach“ (aktiviert),
  „Funksignal“ (standardmäßig deaktiviert) und die Firmwareversion; bei
  Heizkörperthermostaten außerdem die Ventilöffnung, die maximale
  Ventilöffnung, die Temperatur am Ventil, der Ventilzustand und der
  Flüstermodus (leiser Betrieb des Ventilmotors), alle standardmäßig
  deaktiviert, und ein Binärsensor **Ventilproblem** (aktiviert). Er ist an,
  solange das Ventil meldet, dass es zu schwergängig ist, dass sein
  Stellbereich zu groß oder zu klein ist, dass es in einer Fehlstellung steht
  oder dass seine Adaption wartet (zum Beispiel, weil das Thermostat nicht
  richtig montiert ist); sein Attribut `valve_problems` nennt die Zustände.
  Ebenfalls standardmäßig deaktiviert: das Funkprotokoll jedes Geräts
  (einmal gelesen) und der Temperaturgradient eines Heizkörperthermostats in
  K/s (einmal pro Stunde gelesen, solange er deaktiviert ist, aktiviert alle
  15 Minuten, 30 Minuten im cloudschonenden Modus). Beide
  werden nach allen anderen Gerätewerten gelesen, ein Regler mit sehr vielen
  Geräten lässt sie also zuerst weg.
- **Raum und Name** (*erwartet, an keiner echten Anlage getestet*): Wo der
  Regler den Raum eines Funkgeräts (`/devices/deviceN/zone`) oder seinen
  Namen als schreibbar meldet, eine Auswahl **Raum** (die Räume aus der Liste
  des Reglers, nach ihnen benannt) und ein Text **Gerätename**, standardmäßig
  deaktivierte Konfigurations-Entitäten. Der Regler selbst bekommt keines von
  beiden, und ein Gerät, das der Regler als fest in seinem Raum kennzeichnet,
  bekommt keine Raumauswahl. Eine Änderung liest den Wert direkt vor der
  einen Anfrage erneut und wird ohne Senden abgelehnt, wenn der Regler bis
  dahin einen anderen Wert zeigt; sie wird einmal gesendet (der Raum als
  ganze Zahl innerhalb der gemeldeten Grenzen, der Name in Base64 mit 1 bis 32
  Bytes druckbarem Text) und zurückgelesen, nie wiederholt. Beide werden nach
  allen anderen Gerätewerten gelesen, etwa einmal pro Stunde; der Lesewert des
  Raums ist ein deaktivierter Diagnosesensor **Raum (Status)**. Gerätenamen
  sind deine eigenen Daten: Sie bleiben aus der Diagnose heraus.
- **Einstellungen (erwartet, ungetestet):** die Kindersicherung
  (standardmäßig aktiviert), der Temperatur-Offset (nur solange
  das Gerät ihn nutzt) und die Empfindlichkeit der Fenster-offen-Erkennung
  (hoch, mittel, niedrig), beide standardmäßig deaktiviert. Wo die
  Kindersicherung nicht schreibbar ist, gibt es keinen Schalter; ihr Lesewert
  zeigt die Kindersicherung als ein oder aus (eine Diagnose-Entität,
  aktiviert). Die
  Empfindlichkeit bietet nur die Stufen an, die innerhalb der Grenzen und auf
  der Schrittweite liegen, die das Gerät meldet; eine fehlende Grenze zählt
  wie in der App (0,5 bzw. 2,5), sodass ein Gerät ohne Grenzen alle drei
  Stufen anbietet und nur deren Werte (0,5, 1,5, 2,5) geschrieben werden. Mit
  Grenzen, die weniger als zwei Stufen übrig lassen, gibt es keine Auswahl, und die Diagnose zählt das
  als `window_sensitivity_too_few_options`. Eine vom Gerät gelesene Stufe,
  die seine Grenzen nicht anbieten (anderswo eingestellt), wird ebenfalls
  aufgeführt, damit die Auswahl sie zeigt, gesendet wird aber nur eine
  angebotene Stufe. Die echten Grenzen sind noch nicht bestätigt. Offset und
  Empfindlichkeit sind Temperaturdifferenzen: Grenzen in °C, in K oder ohne
  Einheit gelten gleich, innerhalb von ±10 K; ein Gerät, das sie in °F meldet,
  bekommt kein Bedienelement.
- **Ventil kalibrieren** (*erwartet, an keiner echten Anlage getestet*): eine
  Taste für jedes Heizkörperthermostat, dessen Kalibrierungsblatt der Regler
  als schreibbar meldet, eine standardmäßig deaktivierte
  Konfigurations-Entität. **Das Ventil fährt seinen ganzen Weg.** Die
  Kalibrierung kann bis zu einer Minute dauern. Ein Druck liest zuerst den
  Ventilstatus, sendet die Kalibrierung einmal und liest dann den Ventilstatus
  alle 10 Sekunden, bis zu einer Minute lang. Das Attribut
  `calibration_result` zeigt `running`, solange der Status gelesen wird, dann
  `confirmed` (das Ventil meldete eine laufende oder gerade beendete
  Adaption), `problem` (das Ventil meldete einen Problemzustand) oder
  `sent_not_confirmed` (kein solcher Zustand innerhalb der Minute), und
  `calibration_finished_at` die Uhrzeit. Ein zweiter Druck, bevor der erste
  gesendet ist oder solange der Status noch gelesen wird, wird ohne Senden
  abgelehnt.
- **Repeater-Funktion** (*erwartet, an keiner echten Anlage getestet*): ein
  Schalter für einen Zwischenstecker-Repeater, dessen Repeater-Blatt der
  Regler als schreibbar mit den Zeichenketten `true`/`false` meldet, eine
  standardmäßig deaktivierte Konfigurations-Entität. Wo das Blatt nicht
  schreibbar ist, gibt es keinen Schalter; sein Lesewert zeigt die
  Repeater-Funktion als ein oder aus (eine Diagnose-Entität, aktiviert).
  Andere Gerätetypen werden nie danach gefragt; die Diagnose zählt die
  Gerätetypen und die Form des Blatts, ohne Kennungen.
- **Flüstermodus** (*erwartet, an keiner echten Anlage getestet*): ein
  Schalter für jedes Heizkörperthermostat über genau die Zeichenketten
  `true`/`false`, wie die Kindersicherung, eine standardmäßig deaktivierte
  Konfigurations-Entität; eine andere Wertform bekommt keinen Schalter.
- **Nie geschrieben:** Funkgeräte werden am Regler oder in der App
  EasyControl bzw. MyMode angelernt und entfernt: Das Anlernen braucht
  den Funkschlüssel des Geräts, den die Integration nie liest.

Die Geräteeinstellungen werden alle 15 Minuten gelesen.

### Anfragen an die Cloud

Die Integration hält die Last auf der Cloud begrenzt:

- **Discovery:** Sie liest höchstens 512 Pfade, in Batches von höchstens 30
  und höchstens acht Ebenen tief. Auf einem Raumregler werden Zonen-, Programm-
  und Geräteliste zuerst gelesen. Die Einstellungsblätter der Funkgeräte haben
  eine eigene Obergrenze von 192 Pfaden außerhalb der 512: Das erste Blatt
  jedes Geräts kommt zuerst, dann das zweite, sodass die Obergrenze die am
  wenigsten wichtigen Blätter aller Geräte weglässt statt ganzer Geräte.
- **HTTP-5xx-Regel.** Diese Regler antworten mit HTTP 500 auf einen Pfad, den
  sie nicht haben. Eine solche Antwort auf eine Katalog- oder optionale Probe
  gilt als „fehlt“ und zählt nicht zu den drei 5xx-Antworten in Folge, die
  die Discovery beenden. Bei optionalen Proben und Detailblättern von Zonen
  wird ein Eintrag, der in einem Batch mit 5xx beantwortet wurde, nicht noch
  einmal einzeln gelesen. Wurzelpfade, angebotene Referenzen und eine als
  Ganzes fehlschlagende Anfrage behalten die Ausfallregel. Die Regel gilt nur,
  solange die Cloud antwortet: Ein Batch, der nur aus solchen Proben besteht
  (zum Beispiel den Einstellungen der Funkgeräte), nimmt einen bereits zuvor
  gelesenen Pfad mit; antwortet weder dieser Pfad noch ein anderer, zählen die
  5xx-Antworten als Ausfall, nicht als fehlende Teile. Eine 5xx-Antwort
  unterhalb von `/events` oder `/energy` beendet die Discovery nie. Eine
  Ereignisliste, die der Regler nennt, gilt nach einer 5xx-Antwort nicht als
  fehlend; sie wird nach dem Start erneut gesucht.
- **Servicewerte:** Das Kennzeichen zum Nachfüllen, ob der Wärmeerzeuger
  verbunden ist, die Modulationsliste, die Statussymbole, die Busverbindung
  und der Abwesenheitsstatus des ersten Benutzers werden einmal je Discovery
  gelesen, auch wenn der Regler sie nicht auflistet, und die Hybridwerte,
  sobald der Wärmeerzeugertyp einen beliebigen Hybridtyp nennt. Ein Regler ohne
  diese Werte antwortet mit HTTP 500, was als fehlend zählt (die Regel oben);
  die nächste Discovery fragt erneut.
- **Nie gelesen:** Funkschlüssel und Funkkennung jedes Geräts, Benutzer-,
  Installateur-, Passwort-, Standort- und Telefondaten sowie die einzelnen
  Ereigniseinträge (`/events/evN`, `/events/activeEvent`): Die
  Ereignislisten enthalten die Ereignisse, und die Einträge werden nur
  geschrieben. Ein gespeicherter Bestand, der sie noch enthält, verwirft
  sie.
- **Energiehistorie:** höchstens acht Anfragen alle drei Stunden.

Auf dem großen synthetischen Testregler mit allen Funktionen aktiv braucht
die Einrichtung 23 Batch- und 8 Einzelanfragen und eine Stunde regulären
Abfragens etwa 150 Anfragen (152 gemessen). Die Zonenliste, die alle fünf
Minuten gelesen wird, schließt sich Batches an, die ohnehin gesendet werden:
Sie fügt etwa 11 Pfad-Lesungen pro Stunde hinzu, aber keine Anfrage. Die
allgemeinen Regeln stehen unter [Anfrageverhalten](request-behavior.md).

### Ein kurzer Cloud-Aussetzer

Ein Abruf, der ohne Antwort scheitert (keine Verbindung, Zeitüberschreitung,
Serverfehler, Anfragelimit), macht die Entitäten des Raumreglers nicht
für eine Minute `unavailable`. Der Boost-Schalter und seine Zahlen, die
Betriebssaison, die Warmwasser-Sensoren und die Desinfektionszeit, die
Fenster-Empfindlichkeit und die Ventilprobleme der Funkgeräte, die Auswahl des
Heizprogramms und der Ereigniskalender behalten ihre letzten Werte, solange
höchstens drei Abrufe in Folge gescheitert sind und der Ausfall vor weniger
als fünf Minuten begann, wie die allgemeinen Bedienelemente und jede andere
Cloud-Familie. Die Zonen, die Werte der Funkgeräte, die System-Entitäten und
die Klimaentitäten bleiben innerhalb der Gültigkeit ihrer Lesungen
angezeigt. In dieser Zeit wird eine Änderung
mit der Meldung abgelehnt, dass die Cloud nicht erreichbar ist, und nichts
wird gesendet; eine Änderung liest die Einstellung immer zuerst erneut. Eine
abgelehnte Anmeldung, eine gestoppte Quelle, ein unerwarteter Fehler und eine
ausdrückliche Antwort wie 403 oder 404 werden nie gehalten. Siehe
[Ein kurzer Cloud-Aussetzer](reading-validity.de.md#ein-kurzer-cloud-aussetzer). Erwartet,
an einem echten Regler noch nicht beobachtet.

### Anmeldung, lokaler Zugang und ältere Firmware

Melde dich mit der SingleKey ID der App an, in der der Regler eingerichtet
ist, und wähle in der Einrichtung die Marke dieser App. Ob diese Anmeldung
einen CT200 liest, muss noch bestätigt werden; wenn nicht, zeigt die Diagnose
`access_reason: scope_or_permission_denied`.

Für diese Raumregler gibt es **keinen lokalen Zugang**. Ein Raumregler mit
älterer Firmware erscheint erst in der Geräteliste des Kontos, wenn seine
Firmware aktualisiert und er in der aktuellen App mit der SingleKey ID
eingerichtet wurde.

Beantwortet die Cloud den Produkttyp eines Raumreglers
(`/gateway/productType`) mit HTTP 400, während seine übrigen Daten ankommen,
meldet sie das Gerät als nicht unterstützt.
**Einstellungen → System → Reparaturen** zeigt dann „Die Cloud meldet diesen Raumregler als nicht
unterstützt“, das Protokoll enthält eine Warnung, und die Diagnose zeigt
`product_type_status: 400` unter `cloud_data_access`. Der Hinweis endet,
sobald die Cloud den Produkttyp meldet, oder mit einem Neuladen der
Integration. Ein 400 ohne jede andere Antwort des Gateways bleibt eine
gewöhnliche fehlgeschlagene Anfrage. Erwartet, an einem echten Regler noch
nicht beobachtet.
