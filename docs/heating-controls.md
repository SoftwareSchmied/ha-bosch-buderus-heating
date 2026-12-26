# Heating controls

<!-- site:heating -->

## English

This guide describes the controls of the integration.

I added **Settings > Devices & services > Bosch/Buderus Home Comfort > Configure >
Operate appliance**. When an entry contains several PointT gateways, I ask
which appliance to operate first. The dialog groups the discovered controls
into heating circuit, hot water and system tabs. Additional temperature
levels and technical settings stay visible under **More settings** in each tab.
**Escape** closes the dialog just like the header's close button and discards
unsaved edits. If a choice list is open, the first Escape closes that list.

### Everyday use

1. Open **Configure > Operate appliance** and choose the appliance if prompted.
2. Select a heating-circuit, hot-water or system tab and edit the desired fields.
3. Select **Apply** and wait for confirmation. Editing alone does not write.
4. Use **Discard** to undo the draft, or **Escape** to leave without applying it.

For a quick temperature change, open the climate entity from the device page
or a dashboard. Select manual/Heat mode first, then change the target. A mode
change and a temperature change are separate commands and apply immediately.
In Auto, the heating schedule determines the target; the climate does not
override it. A missing room-temperature reading remains unknown.

The hot-water entity opens its own native dialog. It changes the offered
operating mode, while Eco, Eco+ and Comfort start temperatures remain separate
settings. Its active target is a read-only value. See [PointT hot water](pointt-hot-water.md).

### Applying and refreshing drafts

Editing a field changes a draft. **Apply** validates all submitted values
before writing, then confirms each changed setting by reading it back.
**Discard** restores the values displayed when the form opened.
**Reload values** discards the draft and uses the latest regular polling
results. Opening, editing and reloading the dialog do not query the cloud.
German and English labels follow the user's profile language.

Before each write, I also reread the relevant resource and reject a draft
if its value or metadata has changed. Writes are serialized with polling and
other integration writes. This check cannot make cloud writes atomic:
another controller can still act between a read and a write. Multiple
settings are separate transactions. On failure, confirmed earlier changes
remain applied and the last attempted change may have an uncertain outcome.
The dialog explains this and retains the remaining draft.

Every control follows the `used` and `available` flags when the appliance
reports them. A setting reported as not available gets no control (an existing
entity becomes unavailable). A setting reported as not used keeps its control,
but a change is refused before anything is sent. Malformed flags give no
control. Without flags nothing changes. The zone controls of a room controller
keep their own flag rules.

The tabs show the heating circuits in numerical order first, then hot water,
then the system. After **Apply** or **Reload values**, the dialog stays on the
open tab; after a successful write it shows the tab of the last confirmed
change. If a value is rejected, the dialog opens its tab and marks the field
until it is edited. If writing stops, it opens the tab of the affected change.
The arrow keys and spinner of a number field use the step of that setting.
A failed preflight read sends nothing and changes no reading. A change that
was sent but not confirmed keeps its last value shown on its control (number,
selection, switch or water heater), with the attribute
`awaiting_confirmation`; that value is not treated as current, and the
reading of the setting and its other entities return with the next reading.
Only this setting is read again about 5, 15 and 30 seconds later, on every
gateway and access. A reading with the new value confirms the change. If the
value is still different after the last of these reads, the reported value
applies and a notification says that the change has not been taken over so
far; a later reading with the new value removes it. A room controller, which
may take a change over up to an hour later, has its own message instead. Without any
reading within a minute the setting is unavailable until regular polling
reads it again. A further change of the setting meanwhile reads it live on
the gateway first. A change whose request certainly never left (no connection,
or the sign-in failed first) says so, sends nothing and keeps the value shown
as current. A setting whose own reading got no answer in an otherwise
successful cycle stays operable while its last value is shown (at most three
cycles): the change reads it live on the gateway before it sends anything. A
setting that is checked against another reading (for example the control type
of its circuit) is unavailable while that reading is not current, just as its
change would be refused. Before each write the dialog checks
again whether the controls can be used; after a failed cycle it stops with
the reason, as every entity does. Reloading the dialog
does not turn its previous cached value into a current reading.

On the device page, I use short setting names, relevant icons and number
inputs instead of sliders. Home Assistant controls the page layout.
The controls are named like every other entity of their
group, with the group written out: *Heating circuit 1 – Boost* and *Hot
water 1 – Extra hot water* (German *Heizkreis 1 – …*, *Warmwasser 1 – …*); a
circuit name set on the controller stays as the group. The entity IDs follow
these names (for example `number.…_heating_circuit_1_boost_duration`). An
installation set up before 0.9.3 changes them once with the update (for
example from `number.…_hc_1_boost_duration`), unless you set the entity ID
yourself (see [Entity IDs follow the names](entities.md#entity-ids-follow-the-names)).
Unique IDs, custom names, disabled states, history and device assignments
remain intact. A sensor that reads the same value as a control of its
device has *(state)* after its name (German *(Status)*), for example *Heating
circuit 1 – Boost (state)* next to the switch *Heating circuit 1 – Boost*;
this only affects the shown name: its entity ID and a name you set yourself
stay. Controls on the device page still write individually when edited.
The original heating-circuit mode and manual-target controls are under
Configuration; the climate is the combined everyday control.

### Heating-circuit climates

For the corresponding native hot-water display and operating-mode control,
see [PointT hot water](pointt-hot-water.md).

I add one climate entity per eligible, discovered PointT heating circuit.
Its identity uses the gateway and the exact circuit key, including HC2 and
later circuits. It remains on the existing appliance device. Climate entities
can appear during regular polling when the necessary metadata becomes available.
The original number and select entities remain usable by existing automations.

The supported PointT codes map as follows:

| PointT | Home Assistant | Temperature |
| --- | --- | --- |
| `manual` | Heat | Reads and writes `manualRoomSetpoint` |
| `auto` | Auto | Writes `temporaryRoomSetpoint` when the circuit offers it; otherwise exposes `currentRoomSetpoint` as the temperature attribute, changes disabled |
| `off` | Off | No temperature command |

Only advertised, understood codes can be chosen. A current mode that is not
known, not advertised or not writable keeps the climate shown (an unknown
mode as no mode) with every change locked; the state attribute
`write_lock` then reads `mode`. The original select retains additional
advertised codes. A temperature call never changes a mode. Combined mode/temperature
calls are rejected before any write; select the mode separately first. A call
that sends the current mode along with the target (some
cards, scripts and bridges do) is accepted; only a different mode is
rejected. A thermostat that can be switched off can also
be switched on again (`climate.turn_on`, for example by a voice assistant):
an iCom circuit switched off with 0, or a circuit
switched off with its summer/winter switching, in its current mode, otherwise in the
mode the circuit had before the off (kept over a restart of Home Assistant),
otherwise in auto, heat or cool, whichever is offered first. A circuit that
is not off stays as it is.
The thermostat also offers the boost of its circuit as
the preset **Boost** (next to **None**) while it shows the heating side and
the circuit reports a boost the boost switch can change (see below). The
preset writes `boostMode` exactly like the boost switch: it reads the
setting again, sends one request and reads it back. There is no *Away*
preset, because the away mode applies to the whole system. Expected,
untested on a real installation.
Bounds and units come from that circuit. I convert temperatures and steps
between the reported unit and Home Assistant's configured unit.
Without a writable temporary setpoint, Home Assistant's standard thermostat
does not display a target control in automatic mode because this mode does
not support temperature commands there. The reported target remains
available through the climate's `temperature` attribute and the existing
current-target sensor. The same holds in every mode for a
thermostat that is only shown (`write_lock`, a control type without control
here, or a target that cannot be written): its known target, for example the
cooling setpoint of an iCom circuit, is in the `temperature` attribute.

After a confirmed change of a circuit's mode (heating or cooling), manual or
temporary room setpoint, cooling setpoint or cooling level, the values that
depend on it are read again about five seconds later instead of with their own
interval: the active setpoint (`currentRoomSetpoint`), `heatCoolMode`,
`currentSuWiMode`, `switchProgramMode`, `activeSwitchProgram`, the mode and
both setpoints, and with a variable tariff its heating circuit status and
optimization. Only values the circuit reports are read, in one batch. With a
variable tariff in use (a tariff ID), a new mode other than manual heating
(manual cooling counts) and a tariff status other than off, the same values
are read exactly once more about ten seconds after the first reading came in,
with the next refresh Home Assistant allows after it. A change that was not
confirmed or was refused reads nothing afterwards. The zones of a room
controller keep their own list.

### Temporary setpoint in automatic mode

A heating circuit that reports a writable `temporaryRoomSetpoint` with limits
takes a target in automatic mode as well. This is meant for heating circuits
without a room controller; the zones of a room controller keep their own
climates (see [Room controllers](room-controllers.md)), and their circuits get
no heating circuit climate.

- **Target.** In automatic mode the climate writes the target to
  `temporaryRoomSetpoint`. The program stays selected; the controller
  replaces the target for now. In manual mode the climate keeps writing
  `manualRoomSetpoint`.
- **Limits and step.** The target lies within the limits the circuit reports
  for the temporary setpoint and on its reported step, counted from the
  reported minimum (0.5 K without a step). Some circuits report -1 or 0 as
  the minimum because these values end the temporary setpoint or switch the
  circuit off for now. The climate never writes them as a target: its lower
  limit is then the minimum of the manual setpoint, and without one the
  climate offers no target in automatic mode. This lower limit
  stays shown while the last reading of the manual setpoint is still valid,
  so one missed reading does not hide the target; a change still needs a
  current reading.
- **Shown target.** While a temporary setpoint is active (a reading of 0 or
  more), the climate shows it and the attribute `temporary_override` is
  `true`. A negative reading (-1) means none; the climate then shows the
  program's target from `currentRoomSetpoint` and the attribute is `false`.
  A reading of 0 (switched off for now) counts as active, but the climate
  shows the program's target.
- **Clear button.** A button "Clear temporary setpoint" ends an active
  temporary setpoint by writing -1. When the reported limits include -1, it
  must lie on the reported step. I also add the button when the
  limits leave -1 out (for example 5 to 30), because -1 ends a temporary
  setpoint there as well; this button is created disabled, and any negative
  reading afterwards confirms that no temporary setpoint is active. The
  button is available only in automatic mode while a temporary setpoint is
  active. Clearing outside the limits is expected, untested on a real
  device.
- **Write rules.** Each change reads the mode, the temporary setpoint and the
  known heating context on the appliance first and refuses the write when
  one of them has changed. It then sends exactly one request and confirms
  the value by reading it back; it never sends the request again. A
  circuit with the control type `constants` takes no target. The
  control type is read on the appliance together with the other values
  before every climate write (mode, target, temporary setpoint and clear
  button); if it changed since it was shown, nothing is sent. With the
  control type `ISRC` the circuit takes no temporary target and offers no
  clearing; the manual setpoint stays while no listed zone belongs to the
  circuit (see below).
- **No entity of its own.** The temporary setpoint gets no number entity and
  no row in the controls dialog. The existing sensor of the temporary
  setpoint stays as it was.
- **Looked up after a change to automatic mode.** Some controllers offer
  `temporaryRoomSetpoint` only in automatic mode; a K40 answered "not found"
  (404) for it in manual mode. When a circuit's mode
  becomes automatic (changed here, in the app or on the controller) and its
  temporary setpoint is unknown or was answered "not found", I read it once,
  about ten seconds later (a read only, nothing is written). Found, it is
  read with its group from then on, the climate takes a target in automatic
  mode and the clear button follows, without a restart. It is read once per
  change, not again while the mode stays automatic, at most four times per
  circuit and twelve times in all per hour and at least a minute apart; a
  cloud pause or rate limit moves the read to a later poll, and a read
  without an answer is repeated once. Circuits of a room controller are left
  out. Without a temporary setpoint the climate offers no target in automatic
  mode, and Home Assistant itself refuses a target there; select Heat to
  set one. The diagnostics count these reads under
  `circuit_temporary_lookup`. Expected, untested on a real device.

When a temporary setpoint ends by itself (for example at the next switch
point of the program), the climate shows it until the next regular reading
of the temporary setpoint. This whole function is expected, untested on a
real device; reports are welcome.

When the circuit reports the control type `constants` (`controlType`), I
treat it as a circuit that cannot be controlled. The
climate then only shows the circuit: it offers no target, no other mode and
no off command, and a mode or temperature call is refused before any request.
This applies to every gateway that reports this control type. Without a
current reading of `controlType` the last known value applies, so the climate
becomes controllable again only after a reading of another control type.
The manual setpoint, the operating mode and their rows in the
controls dialog follow the same rule: before each change they read the
control type and the setting itself again, nothing is changed on
`constants`, and the limits come from that reading. This is expected,
untested on a real device.

Two more kinds of circuits are only shown, because they
are controlled elsewhere:

- **Externally controlled circuits of a heat pump.** A circuit with the
  control type `external` or `two_zone` (any letter case) on a plant whose
  heat source reads as a heat pump is shown read-only, like a circuit on
  constant values; the HomeCom Easy app offers no control for them either.
  Its climate, its operating mode and its manual setpoint refuse every
  change before any request with the message that the circuit is
  controlled externally, and so do its temperature levels. On a boiler such
  a circuit stays controllable. Whether the plant has a heat pump comes from
  the values the integration already has; the control type is read again
  before every change.
- **Single room control with zones.** A circuit with the control type
  `ISRC` whose zones are listed (`/zones/list`, with the zones assigned to
  the circuit by its radio devices) is shown read-only, including its
  operating mode and manual setpoint: it is controlled through its zones.
  Without a listed zone of the circuit the rule above applies (no temporary
  target, the manual setpoint stays). A zone list that cannot be read keeps
  the last known answer.

Both are locks only; no new request is sent. After an update from a version
before 0.9.3, such a circuit can no longer be controlled from Home Assistant.

I show room temperature only from that circuit's valid `roomtemperature`
resource. I do not substitute a flow temperature, infer active heating from
a temperature difference or claim that a winter-mode flag proves heat output.
No heating-action state is invented. On an iCom gateway a room temperature
without a unit is in °C, and a value outside the plausible range or a known
placeholder value is shown as no reading, as for the sensors.

### A setpoint reported as off

A setpoint that the controller reports as its declared "off" value (an entry
`off` in the state list of the value) is not shown as 0 °C: the sensor becomes
unknown with the attribute `reported_state: off`, and the thermostat shows no
target in automatic mode (attribute `temperature` empty, `target_state: off`;
the mode stays automatic). The same applies to numbers with such a value, for
example hot water temperature levels; writing them keeps the reported limits.
The "off" value also counts when the device sends it as text (`"0"`), and an
entry of the state list that cannot be read does not void
the others; the same holds for the declared low-flow value of a volume flow.
There is no general rule that 0 or less means off. Long-term statistics show a gap
instead of 0 during these periods, and an automation on "setpoint below
15 °C" does not trigger then.

### A setpoint of 0 °C at a switch point

At a switch point of its program, a controller can report the current room
setpoint of a heating circuit as 0 °C for a few minutes before the new level
(seen on a K30 RF). While the circuit runs in automatic mode
(not in summer mode, not cooling), the target sensor and the thermostat keep
the last setpoint for up to 15 minutes instead of 0 °C. A 0 °C that lasts
longer, or one without a recent setpoint (for example right after a start),
is shown as off, as above: unknown with `reported_state: off`. In the modes
off and manual, and on iCom gateways, nothing changes.

### Switching an iCom circuit off

A heating circuit on an iCom gateway whose operating mode
offers no "off" can be switched off from the thermostat: like the HomeCom
Easy app, the integration writes the setpoint 0 to the setpoint of the
current mode (`temporaryRoomSetpoint` in automatic mode,
`manualRoomSetpoint` in manual mode) and confirms it by reading it back. The
thermostat then offers the mode off, but only while the gateway reports that
setpoint as writable. A setpoint of 0 on such a circuit is shown as off: the
thermostat shows the mode off and no target (`target_state: off`), and the
setpoint sensors show unknown with `reported_state: off`.

- Switching on: automatic mode ends the temporary setpoint (-1, as the clear
  button does); heating mode writes the last manual setpoint other than 0,
  which the thermostat keeps over a restart of Home Assistant. Without such
  a value, or with one outside the limits the circuit reports now, heating
  mode is refused with a message to set a target temperature instead. A
  target temperature switches the circuit on as well; another mode only
  changes the mode.
- The manual setpoint number never sends 0; only the thermostat's off does.
- Each change reads the mode, the season and the control type again first;
  if the mode now offers "off" or anything else changed, nothing is sent.

This is expected, untested on a real system; reports are welcome.

### Switching a circuit off with its summer/winter switching

A heating circuit whose operating mode offers no "off"
(only `auto` and `manual`), but whose summer/winter switching
(`suWiSwitchMode`) is writable and offers `off`, can be switched off from
the thermostat. Some K30 and K40 gateways report such circuits. The
thermostat writes `suWiSwitchMode` = `off` and confirms it by reading it
back; the operating mode stays as it is. The thermostat shows off while this
setting reads `off`, whatever the circuit's status (`currentSuWiMode`)
says, also when it was set in the select **Summer/winter switching** or in
the app. I expect this to switch the whole circuit off, its cooling as
well.

- Switching on: heat or auto writes the value the switching had before the
  off (`automatic` or `forced`). The thermostat keeps it over a restart of
  Home Assistant and also takes a value set in the select or the app.
  Without a known value it writes `automatic` (the heating limit decides as
  usual), or `forced` when the circuit does not offer `automatic`. A mode
  other than the current one is written first, then the switching; if the
  mode is refused, nothing else is sent and the circuit stays off; if the
  switching is refused after it, the circuit stays off in the new mode.
  `climate.turn_on` switches on in the current mode.
- A target temperature while the circuit is off changes only the setpoint;
  the circuit stays off.
- Only where the switching offers `off` together with `automatic` or
  `forced` and reads one of these values; not while it reads `cooling`
  (Cooling only), as switching on would change that choice. Not on iCom gateways (they keep the off
  with the setpoint 0 above), not on room controllers, not with the control
  type `ISRC` or `constants`, and not on a plant that reports the central
  season switching (`/system/seasonOptimizer/mode`): which of the two
  settings applies there is not known, so the central select stays the way
  to switch the season. Where the rule does not apply, the thermostat shows
  the operating mode as before. One exception: with the control type `ISRC`
  or `constants` it shows off, for display only, while the plant reports the
  circuit's status (`currentSuWiMode`) as `off`, as the apps show such a
  circuit idle. The setting of the switching does not decide this; the on
  and off switching (`climate.turn_on`, `climate.turn_off`) and a target
  temperature are not offered there and are refused, the switching is never
  written, and without a current, known reading of the status the mode is
  shown. With `ISRC` the operating mode stays writable as before; off is
  then listed among the modes as the state shown, and choosing it is
  refused with a note that the plant reports the circuit idle, unless the
  operating mode itself offers `off`. A circuit whose own operating mode
  is `off` is off by that mode, not only for display: on and off work as
  for any circuit (on: the mode before the off, otherwise auto).
- Each change reads the mode, the season, the control type and the
  switching again first; if anything changed, nothing is sent. Without a
  current reading of the switching nothing is sent either. A reading of the
  switching that only fails for now (no answer in time, a server error or a
  rate limit) keeps its last value shown within its validity limit, as the
  sensors do. After a change that was not confirmed, or while the gateway
  refuses the reading of the switching (for example "not found"), the
  thermostat shows no mode until the switching is read again, at most for
  the validity limit of its last reading; a switching reported as not used,
  or one without a valid reading after that limit, decides nothing and the
  mode is shown as before.
- After a confirmed change of the switching (also in the select), the
  circuit's status is read again about five seconds later.

I tested this with simulated answers only; it is expected, untested on a
real system. Reports are welcome.

### Heating and cooling season

The thermostat follows the circuit's season. It comes from
the circuit's own pair `currentSuWiMode` and `heatCoolMode`:

| `currentSuWiMode` | `heatCoolMode` | Season |
| --- | --- | --- |
| `cooling` | `cool`, `heatCool` or not reported | cooling |
| `forced` | `cool` | cooling |
| `forced` | `heat`, `heatCool` or not reported | heating |
| `off` | any | idle (heating side) |
| `idle` (iCom gateways only) | any | idle (heating side) |
| not reported | `heat`, `heatCool` or not reported | heating |
| anything else, for example `cooling` with `heat` | | unclear |

The central season switching (`/system/seasonOptimizer/mode`,
`/system/globalSeasonOptimizer/currentMode`) does not decide the season of
a circuit; a reading of it that is not valid or not known still makes the
season unclear, and it is read again before every change. While the season
is unclear, the thermostat stays shown with its mode, target and room
temperature, but offers no change (`write_lock` `season`); a change is
refused with a message naming the season. The thermostat never writes the
central season switching (`seasonOptimizer/mode`); it writes a circuit's
summer/winter switching (`suWiSwitchMode`) only to switch a circuit off
whose mode offers no "off", and on again (see
[above](#switching-a-circuit-off-with-its-summerwinter-switching)).

- **K30/K40 gateways, cooling.** On K30/K40 gateways the heating circuit
  thermostat follows the circuit's season like the HomeCom Easy app:
  while the circuit is cooling and reports a cooling mode
  (`cooling/operationMode`, writable with at least two known options), it
  shows and controls the cooling side (attribute `circuit_side: cooling`):
  off, cool (`manual`) and auto, as offered. In cool mode the target is the
  cooling setpoint (`cooling/roomTempSetpoint`, with its reported limits;
  the lowest target lies above its "off" value 0), unless the circuit cools
  without room temperature control (`cooling/controlType` `constant` in any
  letter case, then no target). In auto mode the target is the cooling level
  (`cooling/temperatureLevels/on`) while it is writable, else it is only
  shown. There is no temporary cooling target. Heat mode is refused on the
  cooling side, so an automation that sets `hvac_mode: heat` in summer gets
  a refusal there. A cooling mode that is not writable or offers only one
  option is shown without changes (`write_lock` `mode`). Every change reads
  the season, the control types and the cooling mode again first, sends one
  request and confirms it by reading it back; if the side changed since it
  was shown, nothing is sent. Writing the cooling side is expected, untested
  on a real system.
- **Gateway update needed for cooling.** When the discovery of a K30/K40
  gateway gets 404 for a circuit's cooling control type
  (`cooling/controlType`) and 500 for its cooling mode
  (`cooling/operationMode`), the gateway firmware is too old for the cooling
  of that circuit: like the app, a repair notice names the circuits and asks
  for a gateway update, and the diagnostics show them
  (`cooling_gateway_update`). Nothing is written and no update is started;
  the notice goes away after a discovery without this answer. Expected,
  untested on a real installation.
- **MID controller, cooling.** On a system whose component list names a MID
  controller (`Id` 158) a cooling circuit without a reported cooling mode
  cools in the mode manual: the thermostat shows the cooling side with the
  cooling setpoint as its target and writes only that setpoint, never a
  mode. A cooling mode the gateway reports that is only not current at the
  moment (a failed read) is not treated as missing: the cooling side stays
  locked until it is read again. An idling circuit of such a system that
  supports cooling only (`heatCoolMode` `cool`) also shows its cooling
  side. Expected, untested: no such system has been observed.
- **K30/K40 gateways, cooling without a cooling mode.** The heating side
  stays controllable (mode and manual setpoint), with the attribute
  `season: cooling` as a hint; a temporary setpoint in automatic mode is not
  offered while the circuit cools. Controllers that have no heating side
  while cooling are not recognised separately yet, so the heating side can
  stay offered there as well.
- **iCom gateways, cooling.** On iCom gateways the thermostat stays read-only
  while cooling, as in the MyDevice app: it shows the cooling side (mode and
  cooling setpoint) when the circuit reports it, otherwise its heating
  values, with `write_lock` `season`; every change is refused before any
  request.
- **iCom gateways, summer.** The heating/cooling status knows the summer
  state `idle` (shown as "Summer mode"), and the thermostat stays
  controllable in it. Whether iCom gateways report this value through the
  cloud is not yet confirmed on a real system.

The individual controls of the cooling side (cooling mode, cooling setpoint,
cooling level) remain available and are enabled by default. An installation
set up in summer gets the thermostat as well.

Automated tests include a complete Home Assistant browser flow against a
simulated gateway, covering repeated applies, retained invalid drafts,
uncertain writes and recovery through regular polling.
I tested the controls dialog on the first heating circuit of a real
installation in manual mode. Changing 19.0 to 18.5 °C was confirmed by
read-back from the appliance and by both the number and the climate entity;
I then restored 19.0 °C with the plus button of the climate dialog. The
manufacturer's app showed both values. This does not confirm mode changes,
other circuits or other appliances.

### Heating-circuit climates in HomeKit

The Home Assistant HomeKit bridge shows a climate entity with two
temperatures: the current temperature and the target. Two things can look
wrong on a plant without room sensors; both come from how the bridge treats
the values, not from a reading of the appliance.

- **21 degrees as the current temperature.** A heating circuit reports a
  current temperature only when the controller has a room temperature for it
  (`roomtemperature`). Without one, the climate reports none, which is what
  Home Assistant expects. As far as I can tell from the HomeKit integration,
  the bridge then keeps a fixed start value of 21 degrees for the current
  temperature, so the large number on the tile is that placeholder. The
  target on the tile is the real one. I do not fill the current temperature
  with the supply or outdoor temperature, because neither is a room
  temperature. How to hide the tile is a setting of the bridge, not of this
  integration.
- **Target at night.** In automatic mode the target is the setpoint the
  controller currently applies (day, night or setback per its program).
  A circuit that the controller reports as switched off in
  that period (its declared "off" value, see above) has no target in Home
  Assistant. As far as I can tell, the bridge keeps the last target it had,
  so HomeKit can keep showing the day value at night.

Observed in the diagnostics and screenshots of a user's boiler plant; not
tested with a bridge on my side.

### Heating circuit settings: summer/winter, cooling and temperature levels

A heating circuit gets these settings as number and select
entities (category configuration) and as rows in the controls dialog, when
the circuit reports them writable and with limits or options. I tested
them only with simulated data in
automated tests; they are **expected, untested on a real installation**.
Reports are welcome.

| Setting | Path | Entity | Enabled by default |
| --- | --- | --- | --- |
| Summer/winter switching | `suWiSwitchMode` | select | yes |
| Heating limit outdoor temperature | `suWiThreshold` | number | yes |
| Cooling: room setpoint | `cooling/roomTempSetpoint` | number | yes |
| Cooling: outdoor temperature limit | `cooling/outdoorThreshold` | number | yes |
| Away temperature | `awayTemperature` or `temperatureLevels/awayTemperature` | number | yes |
| Cooling temperature | `cooling/temperatureLevels/on` | number | yes |
| Heating temperature, setback temperature | `temperatureLevels/comfort2`, `eco` | number | yes |

- **Summer/winter switching** of one circuit (iCom/KM200 gateways, some
  K30/K40 gateways): the options are the codes the circuit offers among `automatic`
  (Automatic), `forced` (Heating only), `cooling` (Cooling only) and `off`
  (Off); another code is left out. The central season
  switching of a K40 stays as it is (see [season switching](season-switching.md)).
  After switching to cooling only, the circuit's thermostat follows the
  cooling season (see [heating and cooling season](#heating-and-cooling-season)). A current code that is not known keeps the
  selection, shown as unknown; only known advertised codes can be chosen.
- **Heating limit and cooling threshold:** the outdoor temperatures where
  heating stops and cooling starts. They take effect only in the mode
  automatic; I keep them writable in every mode. The cooling threshold exists
  only while the circuit's summer/winter switching offers cooling. They are
  named like their value, *Heating limit outdoor temperature* and *Cooling:
  outdoor temperature limit*, as are the central thresholds below (*Heating
  limit outdoor temperature* and *Cooling start outdoor temperature*) and the
  threshold of a room controller's circuit; the entity IDs follow these names.
  The cooling threshold of the cooling settings is named like the other
  cooling settings, so that it has a name apart from the cooling threshold
  next to the heating limit (`suWiCoolingThreshold`, *Cooling start outdoor
  temperature*, below), should a circuit report both.
- **Cooling setpoint:** the room target of the cooling (heat pumps with
  cooling only). 0 means "off" and is never written; when the circuit reports
  a minimum of 0 or below, the lowest value offered is the first value of the
  grid above 0. Without reported limits there is no entity.
- **Temperature levels:** only the four known level names are
  operated: heating (`comfort2`), setback (`eco`), away (`awayTemperature`)
  and cooling (`on`). A level with another name stays a reading; the
  diagnostics count such names without showing them. A level without a
  value gets no entity. A level value applies to every switch point of the
  weekly programs that uses this level.
- **Steps:** the step the circuit reports, else 1.0 for the thresholds and
  0.5 for the temperatures, counted from the reported minimum. A value off
  the grid or outside the limits is refused, not rounded.
- **Units:** a temperature setting (the heating limit, the cooling setpoint
  and threshold, the heating, setback, away and cooling levels) that reports
  no unit or an empty one counts in °C; another unit than °C or °F gets no
  control.
- **Write rules:** each change reads the circuit's control type, the setting
  itself and the settings it depends on again on the appliance, in one
  request, right before its one write: the summer/winter switching for the
  two thresholds, the other levels for the heating, setback and away level.
  If one of them changed since it was shown, nothing is sent. The heating
  and setback levels limit each other (the heating level's minimum follows
  the setback level and the other way round); the limits of a level write
  therefore come from this fresh reading. The value is then
  confirmed by reading it back and never sent again.
- **Locks:** with the control type `ISRC` (a room controller runs the
  circuit) none of these settings is changed. With the
  control type `constants` no temperature level is changed. A setting the
  circuit reports as not available gets no control; one it reports as not
  used refuses changes.
- **HMI800 HP Light:** on an iCom gateway whose component list names this
  controller (`Id` 240), a heating circuit offers no program selection
  (`activeSwitchProgram`, also no release of program B), no controls for its heating and setback levels
  (`comfort2`, `eco`) and no editing of its week programs, also not through
  the action `set_switch_points`. Their readings stay. The hot water levels
  and programs remain changeable. As in the app, a hot water circuit does not
  offer its mode `ownprogram` and a heating circuit not its mode `auto` (in
  the selection and in the thermostat); a mode that is the current one stays
  shown. Expected, untested on a real installation.
- **Room controllers:** the circuits of a TC100.2 or CT200 keep their own
  settings (see [room controllers](room-controllers.md)); none of these
  entities is created for them.
- **Only after the room controller check:** these settings are created,
  offered and written only after a finished discovery got a definite answer
  whether the gateway is a room controller (its zone list and product type).
  Until then, for example while a server error leaves that open, they wait,
  so a room controller recognised late never shows them, not even for a
  moment.

### Boost, cooling mode and further circuit settings

A heating circuit gets these further settings as switch,
number and select entities (category configuration) and, for the circuit
ones, as rows in the controls dialog. They are
**enabled by default**, except the open window detection of a circuit, which
no installation I know of reports and which stays disabled. Each exists only
when the gateway reports its path as writable (and with the data named
below), and is **expected, untested on a real installation**; only simulated data in automated tests. Reports are welcome.
A path the gateway does not report gives no entity. Each change reads the
setting again on the appliance right before its one write, sends one request
and is confirmed by reading it back; nothing is sent again.

| Setting | Path | Entity | Condition |
| --- | --- | --- | --- |
| Boost | `boostMode` | switch | the advertised list is exactly `on` and `off`, or there is no list and the current value is `on` or `off` |
| Boost duration | `boostDuration` | number | minimum and maximum, a duration unit |
| Boost temperature | `boostTemperature` | number | minimum and maximum; not on a plant with a heat pump |
| Cooling: operation mode | `cooling/operationMode` | select | the advertised modes `off`, `manual`, `auto` (at least two; a current mode that is not known is shown as unknown) |
| Setpoint optimization | `setpointOptimization` | switch | the advertised list is exactly `on` and `off`, or there is no list and the current value is `on` or `off`; a list of exactly `yes` and `no` gives the same switch (`yes` is on, the advertised value is written) |
| Open window detection | `openWindowDetection/enabled` | switch | only when the path is found |
| Heating limit outdoor temperature (central) | `/system/seasonOptimizer/heatingThreshold` | number | minimum and maximum |
| Cooling start outdoor temperature (central) | `/system/seasonOptimizer/coolingThreshold` | number | only when the path is found, with limits |
| Cooling start outdoor temperature (circuit) | `suWiCoolingThreshold` | number | only when the path is found, with limits |

- **Switches without a list:** a gateway that reports no `allowedValues`
  for a switch and a current `on` or `off` gets the switch with these two
  values. Other advertised values are never taken for on or off; the
  diagnostics list them (`switch.other_advertised_options`).
- **Boost:** the switch starts and ends the circuit's boost; the duration and
  temperature are separate numbers. The remaining time stays a reading.
  A room controller (TC100.2, CT200) has its own boost (see
  [room controllers](room-controllers.md)); there these paths stay readings
  and none of these entities is created.
- **Cooling operation mode:** the mode of the circuit's cooling, the same
  kind of choice as the heating mode. Only the codes `off`, `manual` and
  `auto` are offered; another advertised code is left out. As far as I know
  only one plant with cooling has reported this path so far, so I could not
  check the list on more than one gateway. The reading *Heating/cooling
  mode* (`heatCoolMode`) stays a read-only sensor.
- **Names:** the cooling paths of a circuit have their own names ("Cooling:
  operation mode", "Cooling: control type", "Cooling: manual setpoint",
  "Cooling: temporary room setpoint") in every language, so that they do not
  read like a second operating mode, control type or setpoint of the same
  circuit. The control type of the cooling (`cooling/controlType`) is a
  read-only, disabled sensor.
- **Season thresholds:** the heating limit of the central season switching
  is a number; the two cooling thresholds exist only on a gateway that
  reports them (none of the diagnostics I know does), and are never guessed.
- **Room controllers:** the circuits of a room controller keep their
  contracts; the circuit settings of this table are not created for them.
  Like the other generic circuit settings they wait for the room controller
  check described above.
- The diagnostics count, per function, the paths found, the writable ones and
  those with a list or limits (see [diagnostics](diagnostics.md)).

### Heating curve, room influence and control type of a circuit

A heating circuit without a room controller gets these
settings where the gateway reports them as writable. An iCom gateway reports
the heating curve and the room influence of a circuit with limits; on a
weather-compensated circuit without a room sensor the heating curve is often
the only setting that changes the heat. They are **expected, untested on a
real installation**; only simulated data in automated tests. Reports are
welcome.

| Setting | Path | Entity | Default | Condition |
| --- | --- | --- | --- | --- |
| Heating curve base point | `heatCurveMin` | number | enabled | writable, minimum and maximum, a temperature unit |
| Heating curve end point | `heatCurveMax` | number | enabled | writable, minimum and maximum, a temperature unit |
| Room influence | `roomInfluence` | number | enabled | writable, minimum and maximum; unit K, none or °C; 0 is "off" (no room influence), also below the minimum, and is written only within the limits |
| Control type | `controlType` | select | **disabled** | writable, at least two advertised values besides `ISRC` |

- **Limits and steps:** the limits and the step come from the gateway;
  without a step whole degrees, counted from the minimum. A value off the
  grid or outside the limits is refused, not rounded.
- **Order of the heating curve:** the base point never goes above the end
  point (equal is allowed). Each change reads the other point again in the
  same request; a value that would cross it is refused with a message and
  nothing is sent. Without a current reading of the other point nothing is
  sent either. To move both points past each other, change first the one
  that keeps the order; the controls dialog checks the whole draft and
  writes both points in that order itself.
- **Room influence:** how strongly the room temperature corrects the supply
  temperature, as a temperature difference (shown in K, also where the
  gateway reports °C, without a temperature device class). It only acts
  where the controller measures the room.
- **Control type:** disabled by default, because it changes how the
  controller runs the circuit (for example weather-compensated or room
  temperature controlled). The selection offers the values the gateway
  advertises; the known ones are translated like the reading, others are
  shown as reported. Single room control (`ISRC`) is never offered or
  written: it needs a room controller with its zones and would lock every
  circuit setting here. A circuit that runs on `ISRC` keeps it. After a
  confirmed change the climate entity and the circuit settings follow the
  new control type at once: `constants` makes the climate read-only,
  another type makes it controllable again. The control type is not a row
  of the controls dialog.
- **Write rules:** as for the other circuit settings, each change reads the
  setting, the control type and, for a heating curve point, the other point
  again in one request right before its one write, and is confirmed by
  reading it back. A refused write, a timeout or a read-back without the new
  value gives an error message, and nothing is sent again; during a cloud
  pause nothing is sent. A circuit run by a room controller (`ISRC`) refuses
  these changes.
- **Readings:** the sensors of these paths keep their entity IDs; next to the
  control their name says "(state)".
- **Room controllers:** the circuits of a TC100.2 or CT200 keep their own
  heating curve settings (see [room controllers](room-controllers.md)); none
  of these entities is created for them. Like the other generic circuit
  settings they wait for the room controller check described above.

### Silent mode, low-noise operation and pool

Where the gateway reports the paths below, as writable and with the data
named, the integration offers these further controls. They are **enabled by
default**; they are only created when the gateway reports them; without the
path nothing is created. All but the pool heating
switch appear under the configuration entities of the device; the pool
heating switch is an ordinary control.

- **Silent mode: power reduction** (`/system/silentMode/powerReduction`), a
  whole percentage within the limits the gateway reports (both between 0 and
  100). Without a step reported by the gateway the value moves in steps
  of 10. The silent mode itself (*Silent mode*, a selection of *Off*,
  *Automatic* and *On*) is a separate entity. The HomeCom Easy app does not
  show the silent mode in Germany, Austria, Switzerland and Luxembourg; the
  integration offers it wherever the gateway reports it, in every country.
- **Silent mode: start time** and **Silent mode: stop time**
  (`/system/silentMode/startTime` and `stopTime`), numbers in minutes with the
  limits the gateway reports (within one day); without reported limits from 0
  to 1425 (23:45), like the app. Every spelling of minutes counts, in any
  letter case and also without a unit; another unit (for example hours) gets
  no control. The control shows and writes the minutes as the gateway reports
  them. Without a step reported by the gateway
  the times move in steps of 15 minutes. There is deliberately
  no time entity. Their read-only sensors (disabled by default), like the one
  of the start time of the thermal disinfection
  (`/dhwCircuits/{dhw}/tddayTime`), show the minutes after midnight as a
  clock time (`HH:MM`, for example 22:15) with the attribute
  `minutes_after_midnight`; a value outside one day or in another unit than
  minutes (for example hours) shows unknown.
- **Low-noise operation mode** (`/system/lowNoise/mode`), a select over the
  values the gateway lists (at least two, the current one among them), and
  **Low-noise operation: duration** (`/system/lowNoise/duration`), a number in
  the unit the gateway reports (seconds, minutes or hours) with its limits.
  The values of the mode are shown as the gateway names them. Like the app, a
  start of the low-noise operation (any confirmed mode other than `inactive`)
  writes the duration shown before the change once more right after the
  confirmed mode, so the set duration applies also when the gateway resets
  it with the new mode; the duration is sent once and read back. If it
  cannot be saved, the mode stays set and a notification says so (check the
  duration then). Stopping (`inactive`) writes only the mode.
- **Pool target temperature** of the heat source
  (`/heatSources/poolSetpointTemperature`), with the limits and step the
  gateway reports (without a reported step in steps of 0.5 °C, like the pool
  target under `/pool`), and **Pool mode** (`/pool/additionalHeater/poolMode`), a
  select over the values the gateway lists (at least two, the current one
  among them). The pool target and switch under `/pool` remain separate
  entities.
- **Pool heating** on an iCom gateway (`/heatSources/poolStatus`), a switch
  that writes `on` or `off`, enabled by default. It appears only where the
  gateway reports the pool status as writable with exactly these two values,
  or with no list of values at all while the current value is `on` or `off`
  (a list with any other value gives no switch); the pool status sensor
  stays. On other gateways this path stays a reading.

Every change reads the setting from the gateway first, sends exactly one
request and reads it back; a change is not sent again. No installation we
know of reports the low-noise and the pool paths, and the minutes of the
silent mode window were seen on one installation only. All of this is
expected, but untested on a real plant.

<!-- site:system -->

### Gateway readings: update and clock

For diagnosis, read only and disabled by default: **Automatic updates**
(`/gateway/update/enabled`), **Last update check** (`lastCheck`) and **Last
update** (`lastUpdate`) as texts, exactly as the gateway reports them, and
**LED switch-off time** (`/gateway/leds/inactivityTimeout`, a number as the
gateway reports it; the integration asks once for this path, a gateway
without it answers that it does not exist). Where the gateway reports the LED
switch-off time as writable, it is also a number (*Configuration*, disabled
by default) within the limits and step the gateway reports, 0 to 180 where it
reports none, with the unit only as reported; a change is read fresh, sent
once as a whole number and read back (expected, untested). A further sensor, **Gateway clock
deviation (calculated)**, shows in seconds how far the time of the gateway
(`/gateway/DateTime`) is from the time of Home Assistant when the reading was
received; positive means the gateway runs ahead. A reading without a time zone
is taken as local time of the installation. If the gateway used another
convention, the value would show a multiple of whole hours. None of these
sends a write.

Where the gateway reports its time zone (`/gateway/tzInfo/timeZone`) as
writable, the selection **Time zone** (*Configuration*, disabled by default)
chooses it: from the values the gateway lists, otherwise from the time zone
names Home Assistant knows. A choice writes the name once as a text and reads
it back; the holidays, time programs and logs of the gateway then read their
times in the new zone at once. Only through the cloud; expected, untested.
Starting an offered gateway update and switching the automatic updates are
described under [firmware update](entities.md#firmware-update).

The action **Set gateway clock** (`bosch_buderus_heating.set_gateway_clock`)
sets the date and time of the gateway to the current time of Home Assistant,
only when you call it; nothing sets the clock automatically. Choose the device
of the gateway under **Device** and turn on **Confirm**. The action is
expected to work, but it is untested on a real installation. It sends nothing
in these cases:

- the gateway does not report its clock (`/gateway/DateTime` or
  `/gateway/dateTime`, on a room controller also `/gateway/time/current`)
  as writable;
- a fresh reading right before the change is not exactly date and time
  without a time zone, such as `2026-11-24T10:00:00` (an offset such as
  `+01:00` or an added weekday is refused). A room controller is the
  exception (*expected, untested on a real installation*): its clock is
  written exactly in the form it was read, with its offset and its weekday
  where the reading has them (such as `2026-11-24T10:00:00+01:00 Tu`); a
  weekday that does not match the date or any other form is refused. Its
  `DateTime` leaf is used before `/gateway/time/current`;
- the clock deviates by nearly whole hours (at least 59 minutes and at most
  2 minutes from a full hour): the gateway then probably keeps another time
  convention, and a wrong one would shift every time program by hours;
- **Confirm** is off.

With several gateway devices, these checks (all but the
fresh reading) run for every device first; one that fails stops the action
before any clock is set.

K30/K40 gateways report their clock read-only, so on them the action answers
that the clock is not writable and sends nothing. With firmware 16.00.01 they
also report the system time (`/system/dateTime`) read-only and list an
internet time status (`/gateway/internetTimeStatus`) that the cloud refuses.
The integration only reads the clocks, never writes them, and the refused
status gives no repair notice; with the local access it is a disabled
diagnostic entity (*Internet time status*).

The value is the local time of Home Assistant in its time zone, in the same
form. It is sent once and read back; the clock counts as set when it then
deviates by at most 60 seconds. If the gateway refuses the request, nothing
was changed and nothing is read back; after a request without an answer only
the read-back decides. Nothing is sent again. With **Only check** the action
reads and checks the clock and answers with the time it would set and the
current deviation, without sending. The answer of a change holds the
deviation before and after in seconds. A gateway that synchronises its clock
on its own may set it back later. In the hour that comes twice when the
summer time ends, a time without a zone is read in the way closer to the time
of Home Assistant, so a clock that is right is not refused there. The clock
is set only through the cloud access; a system without a cloud account
refuses the action (see [iCom local access](icom-local-access.md#writing)).

### Variable electricity tariff

An iCom gateway is asked during discovery whether its tariff
optimisation (SmartGrid, TBSO) is on (`/application/tbso/enable`) and for the
number of its tariff (`/application/tbso/electricity/tariffID`). If it
answers, the diagnostic entities **Tariff optimization active** and **Tariff
number (tariff optimization)** appear, both enabled by default (an
installation that had them disabled by the integration gets them enabled
once, unless *Enable newly added entities* is switched off; their entity IDs
stay). The tariff number is a whole number, not an identifier; a value with
decimals shows without them (3.5 shows as 3). Both are read every
hour, so a
change made in the app shows without a restart; a reading not renewed within
three hours is not shown. The state is recognised in any upper or lower case
(for example `On` or `OFF`). The number 0 is the factory setting and the
number 5 stands for a signed-off tariff; both, and a number outside the
limits the gateway reports, mean "no tariff chosen" (attribute
`tariff_selected: false`). A refusal, a missing
path or a server error counts as "not there" and does not affect the rest of
the discovery. The tariff number is never written: choosing a tariff stays in
the EasyRemote or IVT Anywhere app.

**Switching SmartGrid on and off (iCom).** Where the gateway reports
`/application/tbso/enable` as writable with an `on` and an `off` value,
the switch **SmartGrid tariff optimization** appears (*Configuration*,
disabled by default). Switching off is always possible. Switching on works
like the older apps only with a tariff chosen and while every heating
circuit the gateway reports reads exactly `manual`; otherwise the switch
says why and sends nothing. The tariff and every heating circuit are read
again in the same request as the switch. The switch never changes a heating
circuit and never writes the tariff number. Every change is sent once and
read back. Expected, untested on a real installation.

**Changes while SmartGrid is on (iCom).** A new operating mode of a heating
circuit (also from the climate entity or **Operate appliance**) switches
SmartGrid off first, like the apps: the switch is written with its `off`
value and read back, and only then is the mode written, once. A notice in
Home Assistant says that SmartGrid is off now; switch it on again if you
want to keep using it. When SmartGrid cannot be switched off (the gateway
does not report it as writable, refuses or does not confirm it), the mode is
not changed. The room setpoint (also the temporary setpoint, its reset and
switching off with 0) is refused only while the current hour has a known
tariff status, that is while the optimised hours of the current day are
read and the current hour has a value in them; the message asks you to
switch SmartGrid off in the app or with the switch above. The state is read
again right before each change, in the same request as the other checks of
the change; without the path, or with a value that is neither on nor off,
nothing is locked. Temperature levels, the summer/winter switching, the
cooling side of a circuit and hot water stay free. The climate entity offers
no target temperature in that time and shows the attribute `write_lock: tbso`.
Not yet confirmed on a real system with TBSO switched on.

**Optimised hours (iCom heat pump).** On an iCom heat pump whose
tariff optimisation is on with a tariff chosen, the integration asks the
manufacturer's tariff service once a day, read only and through the cloud
access, which hours of the day are optimised. It first takes the way the
HomeCom Easy app takes
(`tariff/gateways/{gateway}/hcRetroBridge/gservice_tariff/relativePrice/{tariff}?recording-type=average`);
when that way does not answer, it asks through the resources of the gateway
(`/gservice_tariff/relativePrice/{tariff}?interval={day}`). The way that
answered is asked first afterwards. That is one request a day, two while the
first way does not answer. The diagnostic
binary sensor **SmartGrid optimised hour** (disabled by default) is on during
an optimised hour, counted in the hour of the gateway clock, and lists the
optimised hours of the day in the attribute `optimised_hours`. While the
gateway clock is already on the next day (shortly before midnight, when it
runs ahead), the sensor has no value. On the days the summer time starts or
ends, an answer with 23 or 25 hours is counted in hours since midnight; with
an answer of another length, an hour that cannot be placed clearly has no
value. After a failed
request it asks again an hour later; a way that refused is asked again on
the next day. Without an answer for the current day the sensor has no
value. A failed read of the
tariff readings themselves keeps the hours as long as those readings stay
shown (3 hours); only switching the optimisation off or another tariff ends
them at once. The diagnostics show the way that answered and, for each way,
the result class and the HTTP status of the last request, never prices or
tariff names. Expected, untested on a real installation; whether the cloud
access answers these paths is not known yet.

**Price of the current hour (iCom heat pump).** The diagnostic sensor
**SmartGrid price of the current hour** (disabled by default) shows the price
of the tariff for the current hour, with the prices of the day in the
attribute `hourly_prices` (not recorded). The prices are read only while
this sensor is enabled: once a day over the way that answered the optimised
hours (`recording-type=actual`), with the same retry rules; that is one more
request a day. Without an answer for today the sensor has no value. A failed
price read changes nothing else. Expected, untested on a real installation.

**K30/K40.** The tariff readings of a K30/K40 (`/system/variableTariff/*`)
are disabled diagnostic sensors. The settings the
gateway reports as writable can also be changed, like in the HomeCom Easy
app. All of these controls are in the *Configuration* category and are
**expected, untested on a real installation**. The two
tariff optimisation switches are enabled by default; the setpoints, the
high-price and low-price switches and the tariff stay disabled:

- **Variable tariff: mid-price setpoint**, **low-price setpoint** and
  **high-price setpoint** (numbers in °C). The gateway keeps the low-price and
  high-price setpoints as deltas from the mid-price setpoint (low = mid +
  `ch/lowPriceDelta`, high = mid − `ch/highPriceDelta`); the numbers show and
  take the absolute temperatures. With °F in Home Assistant they show the
  step converted (0.5 °C is 0.9 °F), and a value set in °F goes to the
  nearest step in °C. A new low-price or high-price setpoint
  writes its delta; a new mid-price setpoint writes the mid-price setpoint and
  then both deltas, so that the low-price and high-price setpoints stay where
  they were. The three values are read right before and again after the
  change, and the absolute setpoints are worked out from what the gateway
  reports. If they do not match the input, the values from before are
  written back and the change ends with an error saying that the conversion
  does not fit. After a request without an answer in time the rest is not
  sent. A value that would leave the limits the gateway reports for one of
  the three paths is refused before anything is sent. The three numbers exist
  only while all three paths are writable with both limits.
- **Tariff optimization heating** and **Tariff optimization hot water**
  (`on`/`off`), **hot water at high price** and **hot water at low price**
  (`yes`/`no`): switches, only where the gateway advertises exactly these two
  values. The readings of heating and hot water say which one they are as
  well (*Tariff optimization heating (state)*, *Tariff status hot water*).
  The hot water readings get the entity IDs of their own names
  (`…_system_tariff_optimization_hot_water`,
  `…_system_tariff_status_hot_water`). In an installation set up before 0.9.3
  they had the same names as the heating readings and so an entity ID with
  `_2` (`sensor.<device>_system_tariff_optimization_2`,
  `sensor.<device>_system_status_2`); after the update the integration
  changes such an `_2` entity ID once at the next start, if Home Assistant
  gave it and the new entity ID is free; settings and history stay with the
  entity. An entity ID you set yourself stays. Automations that use the
  `_2` entity ID need the new one.
- **Variable tariff: tariff**: a selection only over a list of tariffs the
  gateway advertises; without a list it stays a reading.
- **Sign off variable tariff** (a button, disabled by default): only where
  the gateway reports the tariff (`/system/variableTariff/tariffId`) as a
  writable text and a tariff is set. One press writes the empty text once,
  like the app, and reads the tariff back until it reads empty. The
  integration never writes a tariff number; setting the tariff up again is
  done in the HomeCom Easy app.

The prices and the support status of a K30/K40 are readings:

- **Price list** (`/system/variableTariff/priceInfo`): one sensor per part
  of the entry that is valid now (price, **Price level** low/neutral/high,
  **Price status**, start and end); no value without such an entry. The
  price is enabled by default and lists the prices of the day in the
  attribute `prices_today` (not recorded); the other parts stay disabled.
  Besides the regular reading, the list of the current day is read once a
  day with `?interval={day}` like the app, only where the gateway reported
  the path; after a failure once more each hour, after a refusal on the next
  day. A time without an offset counts in the time zone of Home Assistant.
- **Current price level**: the number of
  `/system/variableTariff/currentPriceCatagorization` keeps its sensor; a
  second sensor shows it as low (-1), high (1) or neutral (any other
  number).
- **Support status**: `vta_gateway` when the gateway lists it, else
  `blocked`, else `in_evaluation`, else `not_supported`. The attribute
  `offered` says whether the variable tariff is offered (`vta_gateway` or
  `blocked`), `entries` lists the known entries.

### Ventilation (operating mode and filter time)

Where the gateway reports a ventilation unit (`/ventilation/{zone}`), the
integration offers:

- A select **Ventilation operating mode** on `/ventilation/{zone}/operationMode`,
  with the known modes: `time` (time program), `off`,
  `min`, `red`, `nom`, `max` (fan levels 1 to 4), `dem` (demand), `party`,
  `powerVent` (intensive ventilation), `fireplace`, `fallAsleep` and `freefct`
  (free function). Only modes the unit itself lists are offered; the mode
  `exhaustOnly` (exhaust air only) is never offered.
  The fan level is changed through this mode, not through `exhaustFanLevel`,
  which stays a read-only sensor. **This select is enabled by default**.
  Please note that `off` stops the ventilation of the
  whole unit and `fireplace` changes the air supply for the fireplace function;
  choose them deliberately. On a Vent 5000 C the select appeared (enabled)
  and showed the same mode as the ventilation sensor (confirmed by a user in
  discussion #111); switching the mode has not been reported
  yet.
- A number **Maximum filter run time** on `/ventilation/{zone}/filter/maxRunTime`
  (in months), disabled by default and only with the limits the unit reports.
  The integration does not reset the filter: that takes a separate command,
  which is not read or written here.
- A switch **Summer bypass release** on
  `/ventilation/{zone}/summerBypass/enable` (the unit's values `yes` and
  `no`) and a number **Summer bypass duration** on
  `/ventilation/{zone}/summerBypass/duration` (in the unit the device
  reports, hours on the known units, in whole steps within the reported
  limits, for example 1 to 12), both disabled by default and only where the
  unit lists exactly `yes` and `no` or reports both limits and allows
  writing. The switch is the manual release of the bypass, not the position
  of its flap: the flap can stand open while the release reads `no`. The
  flap position is a reading of the local access (*summer bypass flap*,
  `summerBypass/flapPower`). Both readings also stay as disabled sensors.
  Expected, untested on a real installation.
- A number for the air flow of each level the unit reports writable with
  both limits (`/ventilation/{zone}/ventilationLevels/{level}`, for example
  `max`, `min` and `red`), named after its level like the level sensors,
  within those limits and in the reported step (whole steps without one), in
  the unit reported (usually %, on some units m³/h). Levels the unit reports
  read only stay sensors. Selects **Air quality demand** and **Humidity
  demand** on `/ventilation/{zone}/demand/indoorAirQuality` and
  `demand/relativeHumidity`, over the values the unit lists (at least two,
  the current one among them), shown as the unit names them. All of them are
  disabled by default and appear under the configuration entities. Expected,
  untested on a real installation.

Every change reads the setting from the gateway first, sends exactly one
request and reads it back; a change is not sent again. Nothing is created
where the gateway does not report the path, does not allow writing it, or
reports no matching modes or limits. The ventilation readings `demand/*`,
`sensors/exhaustTemp`, `extractTemp`, `outdoorTemp`, `internalAirQuality` and
`internalHumidity` are available as disabled diagnostic sensors. Expected,
untested on a real plant.

A ventilation unit on an iCom gateway, or on a system whose bus is ModBus
(`/system/bus` = `MODBUS`), is read only: its readings and its program are
shown, but there is no mode selection, no filter run time, no summer bypass
control, no level air flow or demand setting and no editing of the
ventilation program, and a call of an action on such a setting is refused
before anything is sent (diagnostics name the reason
`icom_ventilation_read_only`). This does not apply to ventilation on K30/K40
gateways.

### iCom systems on an EMS1 or CAN bus

Older boilers and heat pumps behind an iCom gateway report the bus `EMS1_0`
or `CAN` (`/system/bus`) and use paths and codes of their own. On such a
system the integration offers these controls instead of the usual ones,
enabled by default and each only where the gateway
reports the path as writable with matching values or limits (expected,
untested on a real installation):

- **Heating circuit mode** (`operationMode`): EMS1 `night`, `day`, `auto`
  and the permanent modes (`permanentlyFrost`, `permanentlyLow`,
  `permanentlyHigh`); CAN `exception`, `normal`, `automatic`. A reading of
  `heating_off` is shown, never offered. The climate entity only shows these
  modes.
- **Temperature levels** of a heating circuit (`temperatureLevels/day` and
  `night` on EMS1, `normal` and `exception` on CAN) with the gateway's
  limits and step. Changing a level changes the stored level permanently;
  it is no temporary override. Each level keeps its own limits from the
  gateway; day and night do not limit each other. On EMS1 the levels of the
  permanent modes (`frost`, `low`, `high`) are numbers as well
  (*Frost protection temperature*, *Reduced temperature*, *Comfort
  temperature*). They are disabled by default on a circuit that also
  reports `day` or `night`, and enabled on a circuit that reports neither
  (for example with a controller FW100, which has only `high`, `low` and
  `frost` and the modes `auto`, `permanentlyFrost`, `permanentlyLow` and
  `permanentlyHigh`). Each circuit decides by its own levels. This default
  applies when the entity is created; an entity that already exists keeps
  its state. The readings of the levels carry the same names (*Comfort
  temperature*, *Day temperature* ...). On some controllers the frost
  protection temperature must not be above the reduced temperature; the
  gateway reports no such limit and then keeps the old value without an
  error. A frost protection temperature above the reduced temperature that
  is not confirmed therefore gets a message with this hint.
- EMS1 only: the **hot water levels** (`temperatureLevels/on` and, where
  the gateway reports it, `off`) with the gateway's limits and step,
  enabled like day and night.
- **Hot water mode**: EMS1 `off`, `on`, `auto`; CAN `Always_Off`,
  `Always_On`, `Automatic`. The water heater shows them as off, on and
  automatic.
- CAN only: the **hot water levels** (`dhwSpLevels/…`), the **active hot water
  level** (`activatedTemperatureLevel`: super saver, eco or comfort, as far as
  listed) and **Extra hot water (hours)** (`extraDhw/time`, in whole hours,
  0 ends it).

Every change reads the setting fresh, sends exactly one request and reads it
back on the iCom schedule; nothing is sent again. This does not apply to EMS2
systems and other gateways.

A CAN system also shows these readings (expected, untested on a real
installation); on any other bus none of them is read:

- the **outdoor temperature** (`/system/sensors/outdoorTemperatures/t1`, in
  °C also without a unit) and the **compressor** (`/systemStates/compressor`,
  as reported), both enabled;
- the **summary alarm** (`/systemStates/summaryAlarm`): only the exact value
  `ON` is an active fault, one without a code, in the usual fault entities
  (see [faults](faults.md)); it ends after two readings without it;
- **extra hot water active** (`extraDhw/activationStatus`, `ON`/`OFF` in any
  case, enabled) and, disabled, its **stop temperature** and **duration**;
- the **active hot water program** (`activeDhwTimeProgram`) and that program
  itself (`dhwTimePrograms/<name>`, one segment a day, see below);
- the **appliance type** (`/system/appliance/type`, disabled), which is the
  plant kind of such a system; the heat source types of the EMS paths are not
  used for it.

The hot water program of a CAN system holds two points a day, a start and an
end. Between them the level of the start point applies, before the start and
from the end on the level of the end point; when both have the same time, the
whole day runs at the level of the end point. The sensor and the schedule
dialog show every day from midnight on in this way. The program can be
changed in the schedule dialog: a day keeps one segment (it starts at 00:00
on one level and can switch once to another level and back), only the levels
the program already holds are offered, a changed day goes out as its two
points and an unchanged day exactly as read. The selection **Active hot
water program** (enabled by default) switches between the programs the
gateway allows (at least two, the current one among them) with one write and
a read-back. About five seconds after a confirmed switch the newly active
program is read once, together with the name again, and shown with its own
sensor; the program sensors and the schedule dialog then hold its switch
points. A switch that is not confirmed reads no program. If this reading
fails, that is no outage (no entity becomes unavailable) and it is not
repeated at once: the program is read again with the regular reading of the
programs (after a refusal of access, HTTP 403, only after its usual pause),
and the next search of the system reads it as well. Each program sensor
carries its program in its name, for example **Hot water 1 – Hot-water time
program A (CAN bus)**, and the attribute `active`: `true` for the program
the gateway names as active, `false` for the others. After a confirmed
switch it moves at once; without a current name of the active program the
attribute is missing. The entity IDs of existing sensors stay as they are.
Expected, untested on a real installation.

The **holiday of a heating circuit** of a CAN system (`holidayMode/startStop`
and `holidayMode/activated`) shows in the circuit's holiday state: on while
the holiday is switched on (`ON`) and the time on the gateway lies within
the period (the time of Home Assistant plus the last deviation of the
gateway clock, `/gateway/DateTime`; without a valid one the time of Home
Assistant). The holiday ends at the start (00:00) of the end date of the
period, so the action names this field **Return day**. A period of a single
day (first day and return day the same) is on for that whole day. The
gateway's **Holiday mode active** sensor includes these holidays too: it is
on while any circuit's holiday is on, also without any holiday slot. The action
`bosch_buderus_heating.set_can_bus_holiday` (gateway device, circuit such as
`hc1`, first day and return day) sets it in two steps, one after the other: first
the period, read back, and only once it is confirmed the switch `ON`, read
back. If the first step fails, nothing else is sent. If the second fails, the
period stays as written and the action says that the holiday is not switched
on. With `active: false` the action only switches the holiday off. A value
the gateway already holds is not sent again. It is refused unless the
gateway reports the bus CAN and both values as writable (expected, untested
on a real installation). The holiday is set only through the cloud access;
a system without a cloud account refuses the action (see
[iCom local access](icom-local-access.md#writing)). With several gateway
devices, every device is checked first (the bus, both
values writable, the dates); one that cannot take the holiday stops the
action before any device is changed.

### Hybrid systems: strategy and energy prices

On a hybrid system (a heat pump with a gas or oil boiler) that reports the
control strategy and the energy prices as writable, the controls below
appear. Writing the electricity price is confirmed on a hybrid system with a
Logamax plus GB172i.2, a WLW MB 5 AR heat pump and the HYC25 hybrid module
on an MX300 (reported by markoox in #138): the read-back and the
manufacturer's app show the written price, and the strategy *Cost optimized*
is read correctly. The feed-in tariff was not tested; the other controls
(strategy selection, gas price or oil price) are **expected, untested on a
real installation**. The strategy is enabled by default;
the energy prices stay **disabled**, enable them in the entity settings
when needed. They are in the *Configuration* category and also in the
**Hybrid** tab of **Operate appliance**.

- **Hybrid control strategy** (a selection on the heat source device):
  offers the strategies the system reports that the integration knows. The
  strategies are *Cost optimized* (the system chooses
  by energy prices and efficiency), *Heat pump optimized*, *Heat pump
  preferred* (the boiler only helps when the heat pump does not suffice and
  for defrosting; comfort can suffer), *Most climate friendly* (comfort can
  suffer), *Boiler only* (the heat pump stays off) and *Bivalent
  alternative* (switching at the bivalence point; reported as
  `bivalentAlternativeMode` or `bivalent_alternative`, both one option).
  When the system reports no list of strategies (or an empty one), the
  selection offers *Cost optimized* and *Heat pump optimized*, like the
  EasyControl app; a current strategy that is neither shows as
  unknown. With a reported list and fewer than two usable strategies there is
  no selection.
- **Electricity price**, **Gas price**, **Oil price** and **Feed-in tariff**
  (numbers on the plant device): shown only when the system reports the price
  as writable; a limit it does not report counts as 0 or 1000, like the
  apps. On a K30/K40 gateway every
  reported energy price can be set, gas and oil also at the same time, like
  the HomeCom Easy app; on a room controller the fuel price follows the heat
  source type like the EasyControl app (the oil price for an oil hybrid, the
  gas price for a gas hybrid, both when the type does not say). The limits,
  the step (a hundredth without one) and the unit
  are the ones the system reports; the number shows that unit and converts
  nothing. A value outside the limits or off the step is refused, not
  rounded: the system would store it rounded and the change could never be
  confirmed. Some systems offer no prices while the strategy is not *Cost
  optimized* (seen on an MX300 with *Heat pump optimized*); the price numbers
  are then unavailable, or not provided after a restart, and come back after
  the switch to *Cost optimized*. The repair notice of missing
  controls does not name them in that time.
- **Bivalence point** (a number in °C, disabled by default): only where the
  system reports `/heatSources/hybrid/bivalentSetpoint` as writable with
  both limits; the step is the reported one, else 0.5 °C.
- **Energy price reminder** (a switch) and **Energy price reminder date** (a
  date), both disabled by default, only where the system reports
  `reminderEnable` (exactly `on`/`off`) and `reminderDate` as writable.
  Like the apps, the date is at the earliest tomorrow, and the reminder is
  switched on only with such a date set: set the date first, then switch the
  reminder on. Switching it off is always possible. After either change both
  are read again.

Every change is read again on the system right before it is sent, sent
once, and confirmed by reading it back; it is never repeated. A value the
system already holds is not sent again. If the system refuses a strategy
because a precondition is missing (HTTP 412), the message says so: for the
hybrid control strategy this is usually missing energy prices, which are
then entered first, in the app or with the energy price numbers above.
Details for automations:

- Use the unit the app shows. If the app shows euro per kilowatt hour, a
  price of 30 cent is `0.30`, not `30`.
- Prices below the lower limit (negative spot prices, for example) are
  refused; limit them in the automation first, as in the example below.
- A market price without taxes and fees leads to a wrong cost decision;
  use the price you actually pay.
- Change a price only when it changes. How often the system accepts prices
  and how quickly the cost-optimized strategy reacts to them has not been
  checked.
- Prices set from Home Assistant do not reset the reminder in the app. The
  sensor **Energy price reminder date** shows the date only while the
  reminder is on and a date is set; the placeholder `0000-00-00` shows as
  unknown.

```yaml
automation:
  - alias: Hybrid electricity price
    triggers:
      - trigger: state
        entity_id: sensor.my_hourly_price
    actions:
      - action: number.set_value
        target:
          entity_id: number.plant_electricity_price
        data:
          value: "{{ [states('sensor.my_hourly_price') | float(0.3), 0] | max | round(2) }}"
```

The sensors **Hybrid control strategy**, the price sensors and the bivalence
point remain; the strategy sensor shows the translated strategy name, and the
PV price is named **Feed-in tariff**.

**Gateway update needed (XCU hybrid manager).** On a K30/K40
whose first hybrid component (place 83 in `/system/info`) is an XCU hybrid
manager and whose gateway firmware is older than 14.00.00, a repair notice
asks for a gateway update. Until then the strategy and price controls are not
offered and existing ones refuse changes, like the HomeCom Easy app; the
readings stay. With an unknown firmware nothing is locked, and the
diagnostics show `gateway_update_required: null`.

### Hybrid systems on a room controller: low-noise mode

A room controller (EasyControl, MyMode) of a hybrid system is
asked for its low-noise mode (`/heatSources/hybrid/lowNoise/shortcut`), but
only when its heat source type is a hybrid (`Hybrid`, `Hybrid_Gas` or
`Hybrid_Oil`). Where it answers, the sensor **Hybrid low noise** shows the
mode (*Off*, *Noise reduction* or *Heat pump off*) with its duration in hours
as the attribute `duration`; it is enabled by default. Where the controller
reports the structure as writable, two controls are created in the
*Configuration* category (enabled by default), like the
EasyControl app:

- **Hybrid low noise mode** (a selection): *Noise reduction* or *Heat pump
  off* starts the mode for the duration below; *Off* ends it and sends the
  duration just read with it. *Heat pump off* leaves the heating to the
  boiler for that time. The controller ends the mode itself after the
  duration.
- **Hybrid low noise duration** (a number, 1 to 24 hours): the duration of the
  next start. It sends nothing itself and keeps its value across a restart;
  until it is set, the duration read from the controller is used (one hour if
  that is outside 1 to 24).

Every change reads the structure first, sends it once as a whole
(`[{"duration": 8, "mode": "active_low"}]`) and reads it back; it is never
repeated. A structure of another shape (no list element, a duration that is
not a whole number) shows as unknown and offers no control. Expected,
untested on a real installation.

<!-- site:schedules -->

### Fuel tank and energy monitoring

Where an appliance reports its fuel tank values under
`/heatSources/energyMonitoring` or under one heat source (`/heatSources/hsN`)
as writable with both limits, they are numbers too: **Tank level**,
**Minimum tank level**, **Maximum tank level** and **Energy monitoring
consumption** (kWh, step as reported, else 0.1) and **Correction factor**
(no unit, step as reported, else 0.01). For example, the tank level is set
after refuelling. They are in the *Configuration* category and disabled by
default. Every change is read again right before it is sent, sent once and
confirmed by reading it back. The readings stay as they are. Expected,
untested on a real installation.

### Heating and hot water schedules

**Configure > Heating and hot water schedules** changes
the weekly programs A and B of a heating circuit and program A of the hot
water. I list a program only when the gateway reports it as writable and
in use, it is read in its clean form, its type is a level program
(`level`, from a current reading where the circuit reports its type), and
every level it uses belongs to the circuit's reported temperature levels.
The program type is written only by its own confirmed step (see **Program
type** below), the program and circuit names only by their text entities.
Time programs are written only through the cloud access, also on an iCom
gateway with a local access; a system without a cloud account does not write
them (see [iCom local access](icom-local-access.md#writing)).

A heating program offers only the temperature levels its
circuit lists, like the app; a circuit that lists no levels keeps `eco` and
`comfort2`. A program that holds a level the circuit does not list can
only be viewed. A program type (`switchProgramMode`) of a value not known,
or an empty one, counts as a program with temperature levels, like the app;
only `absolute` makes it a program with temperatures. An empty heating
program of the type `absolute` is a program with temperatures, and points
can be added. A hot water program that holds temperatures instead of levels
is shown with its temperatures, read-only (`dhw_temperature_points`).

1. Choose a program. The week shows every day's switch points and the limits
   the gateway reports, for example at most 2 points per day, 14 per week and
   times in 15-minute steps. A heating program that is not the active one,
   and the hot water program, which applies only in the hot water mode Auto,
   say so; a hot water program that is not the active one of its circuit
   (where the gateway reports it) says so as well.
2. Edit a day: change the time or level of a switch point, delete it or add
   one, within the reported limits. Or copy a day onto other days.
3. The changes collect in a draft of the whole week. The last step shows the
   changed days before and after. Only then is the week sent.

A heating or hot water week is saved the way the app
saves it: sorted, a switch point with the same value as the one before is
merged into it, and when the first and the last point of the week have the
same value, the first one goes (the last one carries over). The limits per
day and per week count for this written week, so a redundant extra point
does not take a place. A switch point repeated at the same time in the
reading counts with its later entry and is written once.
When saving changes the week in one of these ways, or the program mixes
temperature levels and temperatures, the last step says so before anything
is sent, and "after" shows the week as it is written. A switch point entered
twice at the same time is still refused.

The program is read again just before sending, on a heating circuit
together with its program type. If the program differs from what the dialog
showed, or its type is no longer a level program or cannot be read, nothing
is sent and the dialog says why. The whole week goes out once as a raw JSON
array and is read back; the confirmed program is shown at once. A refusal of
the gateway changes nothing. After a lost answer, a server error or an
accepted request whose answer cannot be read, the outcome is resolved only
by reading, never by sending again; until then the program counts as not
current. The success message repeats the previous switch points, so they
can be set back by hand. Diagnostics count the writes and the switch points
per day, without times or levels.

The selection **Active schedule** switches between programs A and B. It
appears only when the gateway allows at least two values, the current one
among them. A program A or B that cannot be read as a program is left out
of the options; the current one stays shown, so the selection remains. The
options are
`a` and `b`; the reported names are in the attributes `program_names`
and `program_name`. With a single program, as on some heat pumps, there is
no selection.

Where the gateway reports the release of program B of a heating circuit
(`/heatingCircuits/{hc}/switchPrograms/enableB`) as writable with at least
two values, the selection **Time program B release** (configuration,
disabled by default) sets one of the reported values with one write and a
read-back; the circuit's active schedule is read again afterwards. Like the
other settings of a heating circuit, it is not changed while a room
controller runs the circuit (control type `ISRC`), is not offered on a room
controller or with an HMI800 HP Light, and only after the room controller
check. Expected, untested on a real installation.

The selection offers every program the gateway lists,
like the app; `HP_OPTIMIZED` is shown as "No time program", further values
as reported (in lower case, after `a` and `b`). While such a value is
active, the sensors of the programs A and B carry the attribute
`active: false` and the dialog marks both as not active. Selecting a value
other than A or B is expected, untested on a real installation. The sensor
**Active schedule** keeps showing the raw value.

Where the gateway reports the active program of a hot water circuit
(`/dhwCircuits/{dhw}/activeSwitchProgram`), it is shown as a sensor, and a
selection **Active schedule** (enabled by default)
switches it with one write and a read-back, like the app. An iCom gateway reads it once per hot
water circuit during the search of the system, also where the circuit does
not list it; an answer "not found" (HTTP 404) creates nothing and is not
asked again before the next search. Other gateways read it only where it is
listed. Expected, untested on a real installation.

If a gateway answers the program list of a heating circuit
(`/heatingCircuits/{hc}/switchPrograms`) with "not found" (HTTP 404),
program A (`.../switchPrograms/A`) is read directly, once per discovery.
When it answers, its sensor and the changes of its switch points work as
for a listed program; when it is not found either, nothing is created. The
diagnostics name the reason `switch_program_list_404` among the direct
reads. Expected, untested on a real installation.

Changing hot water program A was confirmed on a Logatherm WLW186i-12 E with
an MX400: a switch point changed in Home Assistant showed up in the
manufacturer's app, and setting it back there showed up in Home Assistant
shortly afterwards. The heating programs, the selection of the active
schedule, program B, iCom gateways and programs with absolute temperatures
are tested with simulated data only and stay expected, untested.

#### Further program kinds

The same dialog also lists these programs, where the
gateway reports them:

| Program | Path | Setpoints | Changeable when |
|---|---|---|---|
| Heating program A/B with temperatures | `/heatingCircuits/{hc}/switchPrograms/A` (`B`) with program type `absolute` | Temperature as text, such as `"21.5"`; `"0.0"` is off | the program type reads `absolute`; range and step come from `switchPointMin`, `switchPointMax` and `switchPointResolution`, or are 5 to 30 °C in steps of 0.5 where they are not reported |
| Cooling program | `/heatingCircuits/{hc}/cooling/switchPrograms/A` | `on` or `off` | the circuit's cooling level `cooling/temperatureLevels/on` can be read |
| Zone programs | `/zones/{zone}/switchPrograms/heating` and `.../cooling` | Temperature as text (or as a number, as read) | range and step are reported |
| Ventilation program | `/ventilation/zone1/switchPrograms/cp` | `min`, `red`, `nom`, `max`, `dem`, `off` | the levels are listed as references of `ventilationLevels`; only those are offered |
| WDDW2 hot water program | `/dhwCircuits/dhw1/switchPrograms/program1` | Whole degrees as text, or `off` | `manualSetpoint` reports its range; the unit is switched on, runs in schedule mode and has a time zone |
| Air conditioner programs (PointT gateway of type `rac`) | `/airConditioning/switchPrograms/program1`, `program2` | Mode, temperature and fan speed, such as `cool 24.0 auto`, or `off` | the program configuration is readable; see [air conditioners on a PointT gateway](pointt-air-conditioners.md#changing-switch-points) |

Every one of them also needs the reported limits (`maxNbOfSwitchPoints`,
`maxNbOfSwitchPointsPerDay`, `switchPointTimeRaster`); I never assume
default values for them. Only a heating circuit's program with temperatures
takes 5 to 30 °C in steps of 0.5 when the gateway reports no range or step;
the read-back after the write confirms what the circuit keeps. A program
without the limits is shown as a sensor, not offered for changes, and the
diagnostics name the reason.

Programs are read tolerantly and changed only in their clean
form. A program with further fields, points with further keys, a time such
as `360.0`, a temperature in another form (`"21"`, `"21.50"`, a JSON
number on a heating circuit) or more points than a change keeps to is
shown, but not offered for changes; the diagnostics name the form
(`notes`). A heating or hot water program without
reported limits, with a switch point off the time raster or at 24:00 is
shown as well instead of being hidden: the sensor has its state and its
switch points, and the dialog lists it as "read only" with the week and the
reason. A point at 24:00 applies from midnight on and is kept as read. A
repeated point does not make a heating or hot water program read-only (see
above), nor a cooling, zone or ventilation program: there, too, the later
entry counts and the diagnostics note it; on the WDDW2 and air conditioner
programs it does. A program with more points than the gateway's own limits
(per week or per day) is shown read-only (`program_over_limit`) instead of
being hidden; only a list of more than 504 points is not read. A point with
a day that is not a weekday is placed on no day: the program is shown
read-only (`point_unknown_day`), and the sensor lists such points as read in
the attribute `unassigned_switch_points`. A time raster of 0 counts as 15
minutes, like the app; points off that raster keep the program read-only. A
raster such as `15.0` counts as 15,
larger point limits of the gateway are kept to 168 per week and 48 per day for
a change, an empty program is shown empty and points can be added, and the hot
water level `eco_plus` is read. The selection of the active program A or B
needs only the offered programs read as programs; the gateway runs the
selected one on its own. A point that cannot be read at all still hides its
program. A
temperature outside the range or off the step is refused, never rounded. Off
(`"0.0"`) is always offered in a heating circuit's program with temperatures;
in a zone program only where the program already holds it. The cooling program
is written as program `A` only, the zone heating and cooling programs
separately. The WDDW2 and air conditioner programs are sent as the object
`{"switchPoints": [...]}`; all others go out as a raw array. A WDDW2 day
without points has no setpoint and an air conditioner is off before the
first point of a day; the others carry the previous day's last point over.
These two are written in the form the units accept: a WDDW2 `off`
at 00:00 is left out, and an air conditioner day that follows a day ending
with the unit on gets an explicit `off` at 00:00 (it counts against the
limits).

The sensor of an absolute or zone program shows the temperature scheduled
now, a WDDW2 sensor as well; a switched-off point shows no temperature and
the attribute `scheduled: off`. The attributes also hold `allowed_levels`
(level programs) or `min_setpoint`, `max_setpoint` and `setpoint_step`.

A heating program A/B that mixes temperature levels and
temperatures (as text, such as `"21.5"`) can be viewed and changed: it
needs the reference to the circuit's levels, a readable program
type of a known value (`level`, `levels` or `absolute`) that does not
change until the write, and the reported limits. Its sensor shows the level
or the temperature in effect (`"0.0"` as `off`) and has the attributes
`program_mode: mixed`, `allowed_levels`, `min_setpoint`,
`max_setpoint` and `setpoint_step`. In the dialog a switch point takes a
level or, through **Temperature …**, a temperature. Expected, untested on a
real installation. The sensor's kind is set when it is created: a program
that later becomes a plain program with temperatures shows no state until
the integration is reloaded.

#### Program type

The program type of a heating circuit (temperature levels
or temperatures, `switchProgramMode`) can be changed in the schedule dialog,
like the app: the list offers **change program type** where the gateway
reports the type as writable and lists a type of the other kind. The next
step asks for an explicit confirmation: the heating system then reads every
switch point of programs A and B with the new type; nothing is converted.
Only the type is sent, once, read fresh before and read back after; then
programs A and B are read once and the dialog opens program A as the
heating system reports it. A type that changed meanwhile sends nothing.
Expected, untested on a real installation.

None of these programs has been read or changed on a real installation:
their forms, reading and writing them are expected, untested. A diagnostics file of such a system shows the form
(key names and value types, never values) and helps to confirm it.

#### Weekly view

The week step of the dialog (and the RRC schedule view) shows the week as a
read-only table: seven days from midnight to midnight, one segment per
switch point, its level or temperature as text and colour, the part
carried over from the previous day marked. An RRC day without points says
so and is not shown as off. The view only displays; changes still go
through the dialog steps. If the view cannot be loaded, the text of the
week stays as before. Times are those of the heating system's clock.

#### Program names

The names of programs A and B (`switchPrograms/nameA`, `nameB`) are
decoded as their `valueConfig` says, so a Base64 name shows as text. Where
the gateway reports a name as writable with a complete coding (`charset`,
`codingType` `base64` or `ascii`, `maxLength`), a text entity **Time
program name** changes it (category configuration; enabled by default).
The name is read again before the single write and compared with the one
shown; the read-back compares the decoded name. Too long names and
characters the coding cannot hold are refused; an empty name is not sent.
Program names (A/B) can be changed on K30/K40 gateways only. On an iCom
gateway the program names are not offered for changing, like in the HomeCom
Easy and MyBuderus apps. Expected, untested on a real installation.

On K30/K40 gateways that report a circuit name
(`/heatingCircuits/{hc}/name`, `/dhwCircuits/{dhw}/name`) as writable with
a complete coding, a text entity **Circuit name**, disabled by default,
changes the name stored in the heating system, in the coding the gateway
reports, with the same rules (a UTF-16 name keeps to characters of one code
unit). The device name follows the decoded name unless the device was
renamed in Home Assistant. A name is never written to the log or the
diagnostics. Not on iCom gateways and room controllers. Expected, untested
on a real installation.

A circuit name the gateway reports as writable is read
every five minutes like the program names (every 15 minutes while all its
entities are disabled). A name changed in the app shows without a reload, and
a change made in Home Assistant compares with the current name.

#### Action `bosch_buderus_heating.set_switch_points`

This action sets the switch points of one or more
program sensors from automations and scripts:

```yaml
action: bosch_buderus_heating.set_switch_points
target:
  entity_id: sensor.heating_circuit_1_time_program_a
data:
  mode: replace_days  # or replace_week (default)
  switch_points:
    - {day: sa, time: "08:00", level: comfort2}
    - {day: sa, time: "22:30", level: eco}
  validate_only: false
response_variable: result
```

`level` is a level key (see the sensor attribute `allowed_levels`) or, for
programs with temperatures, a number such as `21.5`. Quotes are safest in
YAML; an unquoted `on`/`off` and a time such as `22:00`, which YAML turns
into a boolean and a number, are understood as well. `expected` (optional)
lists the switch points the program must hold now; otherwise nothing is
sent. The base of every change is a fresh reading of the program; it is
read a second time right before the single PUT, and a change in between
sends nothing. The same rules as in the dialog apply. The response holds,
per target, `result` (`sent`, `unchanged` or `validated`), `confirmed`, the
previous and the new switch points by weekday, never a path or ID. A heating
or hot water week is written as described above; the new switch points are
the written ones, and `merged_switch_points` names the number of points
merged (only when there were any). In a program that mixes levels and
temperatures, `level` is a level key or a number. Several
targets are handled one after the other; one that fails does not undo
another one. Nothing is repeated automatically; an automation that repeats
a call does so on its own account.

Program sensors of programs the gateway reports as writable are
enabled by default when they are first registered, so the action finds its
targets; existing entities keep their state. The action is tested with
simulated data only; the write behind it is the dialog's.

<!-- site:heating-2 -->

### Why is the supply temperature above the setpoint?

While a heat pump heats, its supply temperature often stays a few kelvin
above the current supply setpoint. The sensor **Supply above setpoint
(calculated)** shows this difference (see
[calculated values](calculated-values.md#run-time-per-start-and-supply-above-setpoint)).
In mild weather this is usually normal. Over several mild days (about 4 to
11 °C outdoors) on a real installation, an air-to-water heat pump with one
underfloor circuit and a buffer, the readings showed:

- **Minimum output:** the compressor ran at its lowest speed almost all the
  time it heated. Even that lowest output was more heat than the heating
  curve asked for, so the water warmed up until the floor took the heat
  away. The supply settled about 1 to 3 K above the setpoint (typically
  about 2.4 K). When the setpoint rose or fell by 1 K, neither the
  compressor speed nor the supply changed.
- **Stop:** the heat pump stopped when the supply reached about 4 K above
  the setpoint.
- **Start:** it started again only after the shortfall below the setpoint
  had added up over time (degree minutes, there about 40 K·min). At that
  moment the supply was only 1 to 2 K below the setpoint.
- **Circuit pump and room thermostats:** when many room thermostats closed
  their valves, the circuit pump moved less water, the supply rose faster
  and the heat pump stopped after a short run. Most short runs came from
  this, not from the setpoint.

So a lower heating curve does not lower the supply in mild weather; it
mainly brings the stop point closer, and the heat pump stops more often.
When it gets colder and the house needs more than the minimum output, the
compressor speeds up and the difference shrinks. The start and stop
thresholds and the minimum speed are controller settings that the
interface does not offer (see the next section). These are the values of
one installation; other models and settings can behave differently.

### Values only available in the service menu

Some settings are made in the controller's service menu, usually by the
installer. On heat pumps with a K30/K40 gateway the interface the
integration uses (cloud and local) does not offer them, so the integration
can neither show nor change them:

- the **minimum supply temperature** of a heating circuit (the maximum
  supply temperature is available where the system reports it);
- the **pressure setpoint of the heating circuit pump** (PC1): neither the
  controller signals nor the local or cloud resources of a real
  installation report one;
- the **limits of the auxiliary heater**, such as its maximum power, its
  delay or the outdoor temperature below which it may help; its operating
  mode, status and power are available where reported;
- the **charging delta** of the hot water, that is how far the tank cools
  down before charging starts; the hot water temperatures the system
  reports stay available;
- the **building type**, which the controller uses to damp the outdoor
  temperature;
- the **start and stop thresholds** of the heat pump (degree minutes,
  overshoot) and its minimum compressor speed.

Room controllers of the RRC 2.0 platform report their heating curve and
both supply limits themselves (see [room controllers](room-controllers.md)),
and iCom gateways report the heating curve of a circuit (see
[above](#heating-curve-room-influence-and-control-type-of-a-circuit));
hybrid systems with a hybrid manager report their bivalence point.

<!-- site:heating-de -->

## Deutsch

Diese Anleitung beschreibt die Bedienelemente der
Integration.

Ich habe **Einstellungen > Geräte & Dienste > Bosch/Buderus Home Comfort >
Konfigurieren > Anlage bedienen** ergänzt. Bei mehreren PointT-Gateways
erscheint zuerst eine Anlagenauswahl. Reiter trennen die erkannten Heizkreise,
Warmwasser und die Anlage. Weitere Temperaturstufen und technische
Einstellungen bleiben im jeweiligen Reiter unter **Weitere Einstellungen** sichtbar.
**Escape** schließt den Dialog wie das Kreuz in der Kopfzeile und verwirft
ungespeicherte Eingaben. Bei geöffneter Auswahlliste schließt das erste Escape
zunächst die Liste.

### Im Alltag bedienen

1. Öffne **Konfigurieren > Anlage bedienen** und wähle bei Bedarf die Anlage.
2. Wähle den Reiter für Heizkreis, Warmwasser oder Anlage und ändere die Felder.
3. Wähle **Übernehmen** und warte auf die Bestätigung. Eingeben allein schreibt nicht.
4. **Verwerfen** setzt den Entwurf zurück. **Escape** schließt ohne Übernehmen.

Für eine schnelle Temperaturänderung öffnest du die Klimaentität von der
Geräteseite oder einem Dashboard. Wähle zuerst den manuellen Heizbetrieb und
ändere danach den Sollwert. Betriebsart und Temperatur sind getrennte Befehle
und werden sofort angewendet. Im Automatikbetrieb bestimmt das Heizprogramm
den Sollwert; die Klimaentität überschreibt ihn nicht. Eine fehlende
Raumtemperatur bleibt unbekannt.

Die Warmwasserentität öffnet einen eigenen nativen Dialog. Dort änderst du die
angebotene Betriebsart. Die Starttemperaturen für Eco, Eco+ und Komfort bleiben
getrennte Einstellungen. Der aktive Sollwert ist eine reine Anzeige.
Siehe [PointT-Warmwasser](pointt-hot-water.md).

### Entwürfe übernehmen und Werte aktualisieren

Eingaben bleiben zunächst ein Entwurf. **Übernehmen** prüft alle Eingaben,
schreibt die geänderten Einstellungen und bestätigt jede durch Rücklesen.
**Verwerfen** stellt die beim Öffnen angezeigten Werte wieder her.
**Werte neu laden** verwirft den Entwurf und verwendet die Ergebnisse der
regulären Abfragen. Öffnen, Bearbeiten und Neuladen lösen keine Cloud-Abfrage
aus. Die Texte folgen der Profilsprache.

Vor jeder Änderung lese ich die betreffende Ressource erneut. Geänderte
Werte oder Metadaten führen zum Abbruch. Schreiben und Polling der Integration
laufen dabei nacheinander. Andere Steuerungen können trotzdem zwischen
Rücklesen und Schreiben eingreifen. Mehrere Einstellungen werden einzeln
geschrieben. Bei einem Fehler bleiben bereits bestätigte Änderungen wirksam;
die zuletzt versuchte Änderung kann bereits übernommen worden sein.
Der Dialog erklärt das und erhält die verbleibenden Eingaben.

Alle Regler folgen den Kennzeichen `used` und `available`, wenn die Anlage sie
meldet. Eine als nicht verfügbar gemeldete Einstellung erhält keinen Regler
(eine bestehende Entität wird nicht verfügbar). Eine als nicht genutzt
gemeldete Einstellung behält ihren Regler, eine Änderung wird aber vor dem
Senden abgewiesen. Fehlerhafte Kennzeichen ergeben keinen Regler. Ohne
Kennzeichen ändert sich nichts. Die Zonenregler eines Raumreglers behalten
ihre eigenen Regeln.

Die Reiter zeigen zuerst die Heizkreise in numerischer Reihenfolge, dann
Warmwasser und zuletzt die Anlage. Nach **Übernehmen** oder **Werte neu laden**
bleibt der geöffnete Reiter erhalten; nach erfolgreichem Schreiben zeigt der
Dialog den Reiter der zuletzt bestätigten Änderung. Wird ein Wert abgelehnt,
öffnet der Dialog dessen Reiter und markiert das Feld, bis du es änderst.
Bricht das Schreiben ab, öffnet er den Reiter der betroffenen Änderung.
Pfeiltasten und Drehfeld eines Zahlenfelds verwenden die Schrittweite der
jeweiligen Einstellung.
Eine fehlgeschlagene Vorabprüfung sendet nichts und ändert keinen Messwert.
Bei einer gesendeten, aber unbestätigten Änderung bleibt der letzte Wert an
ihrer Steuerung sichtbar (Zahl, Auswahl, Schalter oder Warmwasserbereiter),
mit dem Attribut `awaiting_confirmation` (wartet auf Bestätigung); dieser
Wert gilt nicht als aktuell, und der Messwert der Einstellung und ihre übrigen
Entitäten kommen mit der nächsten Lesung zurück. Nur diese Einstellung wird
etwa 5, 15 und 30 Sekunden später erneut gelesen, an jedem Gateway und über
jeden Zugang. Zeigt eine Lesung den neuen Wert, ist die Änderung bestätigt.
Steht nach der letzten dieser Lesungen weiter ein anderer Wert da, gilt der
gemeldete Wert, und eine Benachrichtigung meldet, dass die Änderung bisher
nicht übernommen wurde; eine spätere Lesung mit dem neuen Wert entfernt sie.
Ein Raumregler, der eine Änderung bis zu einer Stunde später übernehmen kann,
hat dafür seine eigene Meldung.
Kommt innerhalb einer Minute keine Lesung, ist die Einstellung bis zur
nächsten regulären Abfrage nicht verfügbar. Eine weitere Änderung der
Einstellung liest sie in dieser Zeit zuerst live am Gateway. Eine
Änderung, deren Anfrage sicher nicht abging (keine Verbindung, oder die
Anmeldung scheiterte vorher), meldet das, sendet nichts, und der angezeigte
Wert bleibt aktuell. Eine Einstellung, deren eigene Lesung in einem sonst
erfolgreichen Zyklus keine Antwort bekam, bleibt bedienbar, solange ihr
letzter Wert angezeigt wird (höchstens drei Zyklen): Die Änderung liest sie
vor dem Senden live am Gateway. Eine Einstellung, die gegen eine andere Lesung
geprüft wird (etwa die Regelungsart ihres Kreises), ist nicht verfügbar,
solange diese Lesung nicht aktuell ist, so wie ihre Änderung abgewiesen würde.
Vor jedem Schreiben prüft der Dialog erneut, ob die Bedienung
möglich ist; nach einem gescheiterten Zyklus bricht er mit dem Grund ab, wie
jede Entität. Das Neuladen des Dialogs macht einen
alten gespeicherten Wert nicht wieder zu einem aktuellen Messwert.

Auf der Geräteseite verwende ich kurze Einstellungsnamen, passende Symbole
und Zahlenfelder statt Schiebereglern. Die Anordnung bestimmt Home Assistant.
Die Steuerelemente heißen wie alle übrigen Entitäten ihrer Gruppe, mit
ausgeschriebener Gruppe: *Heizkreis 1 – Boost*, entsprechend *Warmwasser 1 –
…*; ein am Regler gesetzter Kreisname bleibt die Gruppe. Die Entitäts-IDs
folgen diesen Namen (zum Beispiel
`number.…_heating_circuit_1_boost_duration`). Eine vor 0.9.3 eingerichtete
Installation ändert sie einmal mit dem Update (zum Beispiel von
`number.…_hc_1_boost_duration`), außer du hast die Entitäts-ID selbst
gesetzt (siehe
[Entitäts-IDs folgen den Namen](entities.de.md#entity-ids-folgen-den-namen)).
Eindeutige Kennungen, eigene Namen, Deaktivierungen, Historien und
Gerätezuordnungen bleiben erhalten. Ein Sensor, der denselben Wert wie eine
Steuerung seines Geräts liest, trägt *(Status)* hinter seinem Namen, zum
Beispiel *Heizkreis 1 – Boost (Status)* neben dem Schalter *Heizkreis 1 –
Boost*; das betrifft nur den angezeigten Namen: Die Entitäts-ID und ein selbst
gesetzter Name bleiben. Änderungen auf der Geräteseite werden
weiterhin einzeln geschrieben.
Die bisherigen Einzelregler für Heizkreis-Betriebsart und manuellen Sollwert
stehen unter Konfiguration. Die Klimaentität übernimmt die gemeinsame
Alltagsbedienung.

### Klimaentitäten der Heizkreise

Zur passenden nativen Warmwasser-Anzeige und zur Auswahl der Betriebsart
siehe [PointT-Warmwasser](pointt-hot-water.md).

Jeder geeignete, erkannte PointT-Heizkreis erhält eine Klimaentität. Ihre
Kennung enthält das Gateway und den genauen Kreisschlüssel, auch für HC2 und
spätere Kreise. Sie bleibt am bisherigen Anlagengerät. Klimaentitäten können
während der regulären Abfragen erscheinen, sobald die nötigen Metadaten
verfügbar werden. Die ursprünglichen Zahlen- und Auswahlentitäten bleiben für
bestehende Automationen nutzbar.

Die unterstützten PointT-Codes werden so zugeordnet:

| PointT | Home Assistant | Temperatur |
| --- | --- | --- |
| `manual` | Heizen | Liest und schreibt `manualRoomSetpoint` |
| `auto` | Automatisch | Schreibt `temporaryRoomSetpoint`, wenn der Kreis ihn anbietet; sonst steht `currentRoomSetpoint` im Temperaturattribut, Änderungen gesperrt |
| `off` | Aus | Kein Temperaturbefehl |

Nur angebotene, verstandene Codes sind wählbar. Eine aktuelle Betriebsart,
die unbekannt, nicht angeboten oder nicht schreibbar ist, lässt die
Klimaentität sichtbar (eine unbekannte ohne Betriebsart), jede Änderung ist
dann gesperrt; das Zustandsattribut `write_lock` lautet `mode`. Die
ursprüngliche Auswahl bietet weiterhin zusätzliche gemeldete Codes an.
Temperaturbefehle wechseln niemals die Betriebsart. Kombinierte Befehle für
Betriebsart und Temperatur werden vor dem Schreiben abgewiesen; wähle die
Betriebsart zuerst getrennt. Ein Befehl, der die aktuelle Betriebsart mit dem
Ziel mitschickt (manche Karten, Skripte und Brücken tun das), wird angenommen;
nur eine andere Betriebsart wird abgewiesen. Ein Thermostat, das sich
ausschalten lässt, lässt sich auch wieder einschalten (`climate.turn_on`, etwa
per Sprachassistent): ein mit 0 ausgeschalteter iCom-Kreis oder ein mit seiner
Sommer-/Winterumschaltung ausgeschalteter Kreis in seiner aktuellen
Betriebsart, sonst in der Betriebsart vor dem Ausschalten (bleibt über einen
Neustart von Home Assistant erhalten), sonst automatisch, Heizen oder Kühlen,
je nachdem, was zuerst angeboten wird. Ein Kreis, der nicht aus ist, bleibt,
wie er ist.
Außerdem bietet das Thermostat den Boost seines Kreises
als Voreinstellung **Boost** (neben **Keine**) an, solange es die Heizseite
zeigt und der Kreis einen Boost meldet, den der Boost-Schalter ändern kann
(siehe unten). Die Voreinstellung schreibt `boostMode` genau wie der
Boost-Schalter: Sie liest die Einstellung frisch, sendet eine Anfrage und
liest zurück. Eine Voreinstellung *Abwesend* gibt es nicht, weil der
Abwesenheitsmodus für die ganze Anlage gilt. Erwartet, an keiner echten
Anlage getestet.
Grenzen und Einheiten stammen aus dem jeweiligen Heizkreis. Temperaturen und
Schrittweiten rechne ich zwischen der gemeldeten Einheit und der in Home
Assistant eingestellten Einheit um.
Ohne schreibbaren vorübergehenden Sollwert zeigt Home Assistants
Standardthermostat im Automatikbetrieb keinen Sollwertregler, weil diese
Betriebsart dort keine Temperaturbefehle unterstützt. Der gemeldete Sollwert
steht im Attribut `temperature` der Klimaentität und im bestehenden Sensor
für den aktuellen Sollwert zur Verfügung. Das gilt in jeder
Betriebsart auch für ein Thermostat, das nur angezeigt wird (`write_lock`,
eine Regelungsart ohne Regelung hier oder ein nicht schreibbares Ziel): Sein
bekanntes Ziel, etwa der Kühl-Sollwert eines iCom-Kreises, steht im Attribut
`temperature`.

Nach einer bestätigten Änderung der Betriebsart eines
Kreises (Heizen oder Kühlen), des manuellen oder des vorübergehenden
Raumsollwerts, des Kühl-Sollwerts oder der Kühlstufe werden
die davon abhängigen Werte etwa fünf Sekunden später erneut
gelesen statt erst in ihrem eigenen Takt: der aktive Sollwert
(`currentRoomSetpoint`), `heatCoolMode`, `currentSuWiMode`,
`switchProgramMode`, `activeSwitchProgram`, die Betriebsart und beide
Sollwerte sowie bei variablem Tarif dessen Heizkreisstatus und Optimierung.
Gelesen werden nur Werte, die der Kreis meldet, in einer Anfrage. Ist ein
variabler Tarif in Gebrauch (eine Tarif-ID), die neue Betriebsart nicht
manuelles Heizen (manuelles Kühlen zählt mit) und der Tarifstatus nicht aus,
werden dieselben Werte genau einmal mehr gelesen, etwa zehn Sekunden nachdem
die erste Lesung angekommen ist, mit der nächsten Aktualisierung, die Home
Assistant danach zulässt. Eine nicht bestätigte oder abgelehnte Änderung
liest danach nichts. Die Zonen eines Raumreglers behalten ihre eigene Liste.

### Vorübergehender Sollwert im Automatikbetrieb

Ein Heizkreis, der einen schreibbaren `temporaryRoomSetpoint` mit Grenzen
meldet, nimmt auch im Automatikbetrieb einen Sollwert an. Das ist für
Heizkreise ohne Raumregler gedacht; die Zonen eines
Raumreglers behalten ihre eigenen Klimaentitäten (siehe
[Raumregler](room-controllers.md)), und ihre Kreise erhalten keine
Klimaentität für den Heizkreis.

- **Sollwert.** Im Automatikbetrieb schreibt die Klimaentität den Sollwert in
  `temporaryRoomSetpoint`. Das Programm bleibt gewählt; der Regler ersetzt
  den Sollwert vorerst. Im manuellen Betrieb schreibt die Klimaentität
  weiter `manualRoomSetpoint`.
- **Grenzen und Schrittweite.** Der Sollwert liegt innerhalb der Grenzen, die
  der Kreis für den vorübergehenden Sollwert meldet, und auf seiner
  gemeldeten Schrittweite, gezählt ab dem gemeldeten Minimum (0,5 K ohne
  Schrittweite). Manche Kreise melden -1 oder 0 als Minimum, weil diese Werte
  den vorübergehenden Sollwert beenden oder den Kreis vorerst ausschalten.
  Die Klimaentität schreibt sie nie als Sollwert: Ihre Untergrenze ist dann
  das Minimum des manuellen Sollwerts, und ohne dieses bietet die
  Klimaentität im Automatikbetrieb keinen Sollwert an. Diese Untergrenze
  bleibt sichtbar, solange die letzte Lesung des manuellen
  Sollwerts noch gültig ist; eine einzelne verpasste Lesung blendet den
  Sollwert also nicht aus. Eine Änderung braucht weiter eine aktuelle
  Lesung.
- **Angezeigter Sollwert.** Solange ein vorübergehender Sollwert aktiv ist
  (ein Wert von 0 oder mehr), zeigt die Klimaentität ihn, und das Attribut
  `temporary_override` ist `true`. Ein negativer Wert (-1) heißt: keiner;
  die Klimaentität zeigt dann den Sollwert des Programms aus
  `currentRoomSetpoint`, und das Attribut ist `false`. Ein Wert von 0
  (vorerst ausgeschaltet) gilt als aktiv, die Klimaentität zeigt aber den
  Sollwert des Programms.
- **Taste zum Aufheben.** Eine Taste **Vorübergehenden Sollwert aufheben**
  beendet einen aktiven vorübergehenden Sollwert, indem sie -1 schreibt.
  Schließen die gemeldeten Grenzen -1 ein, muss der Wert auf der gemeldeten
  Schrittweite liegen. Ich lege die Taste auch an, wenn die
  Grenzen -1 auslassen (zum Beispiel 5 bis 30), weil -1 den vorübergehenden
  Sollwert auch dort beendet; diese Taste ist standardmäßig deaktiviert, und
  jeder negative Wert danach bestätigt, dass kein vorübergehender Sollwert
  aktiv ist. Die Taste ist nur im Automatikbetrieb verfügbar, solange ein
  vorübergehender Sollwert aktiv ist. Das Aufheben außerhalb der Grenzen ist
  erwartet, aber an einem echten Gerät ungetestet.
- **Schreibregeln.** Jede Änderung liest zuerst die Betriebsart, den
  vorübergehenden Sollwert und den bekannten Heizkontext an der Anlage und
  lehnt das Schreiben ab, wenn sich davon etwas geändert hat. Dann sendet sie
  genau eine Anfrage und bestätigt den Wert durch Rücklesen; sie sendet die
  Anfrage nie erneut. Ein Kreis mit der Regelungsart `constants` nimmt
  keinen Sollwert an. Die Regelungsart wird vor jedem Schreiben der
  Klimaentität (Betriebsart, Sollwert, vorübergehender Sollwert und Taste zum
  Aufheben) zusammen mit den anderen Werten an der Anlage gelesen; hat sie
  sich seit der Anzeige geändert, wird nichts gesendet. Mit der Regelungsart
  `ISRC` nimmt der Kreis keinen vorübergehenden Sollwert an und bietet kein
  Aufheben; der manuelle Sollwert bleibt, solange keine gelistete Zone zum
  Kreis gehört (siehe unten).
- **Keine eigene Entität.** Der vorübergehende Sollwert erhält keine
  Zahlenentität und keine Zeile im Bedienungsdialog. Der bestehende Sensor
  des vorübergehenden Sollwerts bleibt, wie er war.
- **Nach einem Wechsel in den Automatikbetrieb nachgelesen.** Manche Regler
  bieten `temporaryRoomSetpoint` nur im Automatikbetrieb an; ein K40
  antwortete im manuellen Betrieb mit „nicht gefunden“ (404). Ich lese ihn
  einmal, etwa zehn Sekunden später, wenn die Betriebsart eines
  Kreises auf automatisch wechselt (hier, in der App oder am Regler) und sein
  vorübergehender Sollwert unbekannt ist oder mit „nicht gefunden“
  beantwortet wurde (nur lesen, nichts wird geschrieben). Wird er gefunden,
  wird er ab dann mit seiner Gruppe gelesen, die Klimaentität nimmt im
  Automatikbetrieb einen Sollwert an und die Taste zum Aufheben folgt, ohne
  Neustart. Gelesen wird einmal je Wechsel, nicht erneut, solange die
  Betriebsart automatisch bleibt, höchstens viermal je Kreis und zwölfmal
  insgesamt pro Stunde und mindestens eine Minute auseinander; eine
  Cloud-Pause oder ein Ratenlimit verschiebt das Lesen auf eine spätere
  Abfrage, und ein Lesen ohne Antwort wird einmal wiederholt. Kreise
  eines Raumreglers bleiben außen vor. Ohne vorübergehenden Sollwert bietet
  die Klimaentität im Automatikbetrieb keinen Sollwert an, und Home Assistant
  selbst lehnt dort einen Sollwert ab; wähle zum Einstellen „Heizen“. Die
  Diagnose zählt diese Lesungen unter `circuit_temporary_lookup`. Erwartet,
  aber an einem echten Gerät ungetestet.

Endet ein vorübergehender Sollwert von selbst (zum Beispiel am nächsten
Schaltpunkt des Programms), zeigt die Klimaentität ihn bis zur nächsten
regulären Lesung des vorübergehenden Sollwerts. Diese ganze Funktion ist
erwartet, aber an einem echten Gerät ungetestet; Rückmeldungen sind
willkommen.

Meldet der Heizkreis die Regelungsart `constants` (`controlType`), behandle
ich ihn als nicht bedienbaren Kreis. Die Klimaentität zeigt den Kreis dann nur
an: kein Sollwert, keine andere Betriebsart, kein Ausschalten; ein Befehl für
Betriebsart oder Temperatur wird vor jeder Anfrage abgewiesen. Das gilt für
jedes Gateway, das diese Regelungsart meldet. Ohne aktuelle Lesung von
`controlType` gilt der zuletzt bekannte Wert; bedienbar wird die Klimaentität
erst wieder nach einer Lesung einer anderen Regelungsart. Der manuelle
Sollwert, die Betriebsart und ihre Zeilen im Bedienungsdialog folgen derselben
Regel: Vor jeder Änderung lesen sie die Regelungsart und die Einstellung
selbst neu, bei `constants` wird nichts geändert, und die Grenzen kommen aus
dieser Lesung. Erwartet, aber an einem echten Gerät
ungetestet.

Zwei weitere Arten von Kreisen werden nur angezeigt, weil
sie anderswo geregelt werden:

- **Extern geregelte Kreise einer Wärmepumpe.** Ein Kreis mit der
  Regelungsart `external` oder `two_zone` (in beliebiger Schreibweise) an
  einer Anlage, deren Wärmeerzeuger als Wärmepumpe gilt, wird nur lesend
  gezeigt, wie ein Kreis mit konstanten Werten; auch die App HomeCom Easy
  bietet dafür keine Bedienung. Klimaentität, Betriebsart und manueller
  Sollwert lehnen jede Änderung vor jeder Anfrage mit der Meldung ab, dass der
  Kreis extern geregelt wird, ebenso seine Temperaturstufen. An einem Kessel
  bleibt ein solcher Kreis bedienbar. Ob die Anlage eine Wärmepumpe hat, kommt
  aus den Werten, die die Integration schon hat; die Regelungsart wird vor
  jeder Änderung neu gelesen.
- **Einzelraumregelung mit Zonen.** Ein Kreis mit der Regelungsart `ISRC`,
  dessen Zonen gelistet sind (`/zones/list`, mit den Zonen, die ihm über ihre
  Funkgeräte zugeordnet sind), wird nur lesend gezeigt, auch Betriebsart und
  manueller Sollwert: Er wird über seine Zonen geregelt. Ohne gelistete Zone
  des Kreises gilt die Regel oben (kein vorübergehendes Ziel, der manuelle
  Sollwert bleibt). Eine Zonenliste, die sich nicht lesen lässt, behält die
  letzte bekannte Antwort.

Beides sind nur Sperren; es wird keine neue Anfrage gesendet. Nach einem
Update von einer Version vor 0.9.3 lässt sich ein solcher Kreis nicht mehr aus
Home Assistant bedienen.

Die Raumtemperatur stammt ausschließlich aus einem gültigen
`roomtemperature`-Messwert dieses Kreises. Vorlauftemperaturen werden nicht
ersatzweise verwendet. Ein aktives Heizen wird nicht aus Temperaturen oder
der Sommer-/Winterumschaltung abgeleitet, und kein Zustand der Heizaktion
wird erfunden. An einem iCom-Gateway ist eine
Raumtemperatur ohne Einheit in °C, und ein Wert außerhalb des plausiblen
Bereichs oder ein bekannter Platzhalter erscheint wie bei den Sensoren als
kein Messwert.

### Ein als „aus“ gemeldeter Sollwert

Ein Sollwert, den der Regler mit seinem erklärten Aus-Wert meldet (ein Eintrag
`off` in der Zustandsliste des Werts), erscheint nicht
als 0 °C: Der Sensor wird unbekannt mit dem Attribut `reported_state: off`,
und das Thermostat zeigt im Automatikbetrieb kein Ziel (Attribut
`temperature` leer, `target_state: off`; die Betriebsart bleibt
automatisch). Dasselbe gilt für Zahlen mit einem solchen Wert, etwa
Warmwasser-Temperaturstufen; beim Schreiben gelten weiter die gemeldeten
Grenzen. Der Aus-Wert zählt auch, wenn das Gerät ihn als
Text sendet (`"0"`), und ein Eintrag der Zustandsliste, der sich nicht lesen
lässt, macht die anderen nicht ungültig; dasselbe gilt für den erklärten
Wert für geringen Durchfluss eines Volumenstroms. Eine allgemeine Regel „0 oder weniger heißt aus“ gibt es nicht.
Langzeitstatistiken zeigen in diesen Zeiten eine Lücke statt 0, und eine
Automation auf „Sollwert unter 15 °C“ löst dann nicht aus.

### Ein Sollwert von 0 °C an einem Schaltpunkt

An einem Schaltpunkt seines Zeitprogramms kann ein Regler den aktuellen
Raumsollwert eines Heizkreises für einige Minuten als 0 °C melden, bevor die
neue Stufe kommt (gesehen an einem K30 RF). Der Sollwert-Sensor und das
Thermostat behalten im Automatikbetrieb (nicht im Sommerbetrieb,
nicht beim Kühlen) bis zu 15 Minuten den letzten Sollwert statt 0 °C. Dauert
0 °C länger oder gibt es keinen aktuellen Sollwert (etwa direkt nach einem
Start), erscheint er wie oben als aus: unbekannt mit `reported_state: off`.
In den Betriebsarten Aus und Manuell und an iCom-Gateways ändert sich nichts.

### Einen iCom-Kreis ausschalten

Ein Heizkreis an einem iCom-Gateway, dessen Betriebsart kein „Aus“ anbietet,
lässt sich am Thermostat ausschalten: Wie die App
HomeCom Easy schreibt die Integration den Sollwert 0 in den Sollwert der
aktuellen Betriebsart (`temporaryRoomSetpoint` im Automatikbetrieb,
`manualRoomSetpoint` im manuellen Betrieb) und bestätigt ihn durch
Rücklesen. Das Thermostat bietet die Betriebsart Aus dann an, aber nur,
solange das Gateway diesen Sollwert als schreibbar meldet. Ein Sollwert 0 an
einem solchen Kreis erscheint als aus: Das Thermostat zeigt die Betriebsart
Aus und kein Ziel (`target_state: off`), und die Sollwert-Sensoren zeigen
unbekannt mit `reported_state: off`.

- Einschalten: Automatikbetrieb beendet den vorübergehenden Sollwert (-1, wie
  die Aufheben-Taste); Heizbetrieb schreibt den letzten manuellen Sollwert
  außer 0, den das Thermostat über einen Neustart von Home Assistant behält.
  Ohne einen solchen Wert, oder mit einem außerhalb der Grenzen, die der Kreis
  jetzt meldet, wird Heizbetrieb mit der Meldung abgelehnt, stattdessen eine
  Zieltemperatur zu setzen. Eine Zieltemperatur schaltet den Kreis ebenfalls
  ein; eine andere Betriebsart ändert nur die Betriebsart.
- Die Zahl des manuellen Sollwerts sendet nie 0; das tut nur das Aus des
  Thermostats.
- Jede Änderung liest zuerst Betriebsart, Saison und Regelungsart neu; bietet
  die Betriebsart jetzt „Aus“ an oder hat sich sonst etwas geändert, wird
  nichts gesendet.

Erwartet, an keiner echten Anlage getestet; Rückmeldungen sind willkommen.

### Einen Kreis mit seiner Sommer-/Winterumschaltung ausschalten

Ein Heizkreis, dessen Betriebsart kein „Aus“ anbietet (nur `auto` und
`manual`), dessen Sommer-/Winterumschaltung (`suWiSwitchMode`) aber schreibbar
ist und `off` anbietet, lässt sich am Thermostat
ausschalten. Manche K30- und K40-Gateways melden solche Kreise. Das
Thermostat schreibt `suWiSwitchMode` = `off` und bestätigt es durch
Rücklesen; die Betriebsart bleibt, wie sie ist. Das Thermostat zeigt Aus,
solange diese Einstellung `off` lautet, unabhängig vom Status des Kreises
(`currentSuWiMode`), auch wenn sie in der Auswahl
**Sommer-/Winterumschaltung** oder in der App gesetzt wurde. Ich erwarte,
dass damit der ganze Kreis aus ist, auch sein Kühlen.

- Einschalten: Heizen oder Automatisch schreibt den Wert, den die
  Umschaltung vor dem Ausschalten hatte (`automatic` oder `forced`). Das
  Thermostat behält ihn über einen Neustart von Home Assistant und übernimmt
  auch einen Wert, der in der Auswahl oder der App gesetzt wurde. Ohne
  bekannten Wert schreibt es `automatic` (die Heizgrenze entscheidet wie
  gewohnt), oder `forced`, wenn der Kreis `automatic` nicht anbietet. Eine
  andere als die aktuelle Betriebsart wird zuerst geschrieben, dann die
  Umschaltung; wird die Betriebsart abgelehnt, wird nichts weiter gesendet
  und der Kreis bleibt aus; wird danach die Umschaltung abgelehnt, bleibt
  der Kreis in der neuen Betriebsart aus. `climate.turn_on` schaltet in der
  aktuellen Betriebsart ein.
- Eine Zieltemperatur bei ausgeschaltetem Kreis ändert nur den Sollwert; der
  Kreis bleibt aus.
- Nur, wenn die Umschaltung `off` zusammen mit `automatic` oder `forced`
  anbietet und einen dieser Werte liest; nicht, solange sie `cooling` (Nur
  Kühlbetrieb) liest, weil das Einschalten diese Wahl ändern würde. Nicht an iCom-Gateways (dort
  bleibt das Ausschalten mit dem Sollwert 0 oben), nicht an Raumreglern,
  nicht mit der Regelungsart `ISRC` oder `constants` und nicht an einer
  Anlage, die die zentrale Saisonumschaltung (`/system/seasonOptimizer/mode`)
  meldet: Welche der beiden Einstellungen dort gilt, ist nicht bekannt,
  deshalb bleibt dort die zentrale Auswahl der Weg, die Saison zu wechseln.
  Wo die Regel nicht gilt, zeigt das Thermostat die Betriebsart wie bisher.
  Eine Ausnahme: Mit der Regelungsart `ISRC` oder `constants` zeigt es Aus,
  nur zur Anzeige, solange die Anlage den Status des Kreises
  (`currentSuWiMode`) als `off` meldet, so wie die Apps einen solchen Kreis
  im Ruhezustand zeigen. Die Einstellung der Umschaltung entscheidet das
  nicht; das Ein- und Ausschalten (`climate.turn_on`, `climate.turn_off`)
  und eine Zieltemperatur werden dort nicht angeboten und abgelehnt, die
  Umschaltung wird nie geschrieben, und ohne aktuelle, bekannte Lesung des
  Status wird die Betriebsart gezeigt. Bei `ISRC` bleibt die Betriebsart
  wie bisher schreibbar; Aus steht dann als gezeigter Zustand in der Liste
  der Betriebsarten, und seine Wahl wird mit einem Hinweis abgelehnt, dass
  die Anlage den Kreis im Ruhezustand meldet, außer die Betriebsart selbst
  bietet `off` an. Ein Kreis, dessen eigene Betriebsart `off` ist, ist
  über diese Betriebsart aus und nicht nur zur Anzeige: Ein und Aus wirken
  wie bei jedem Kreis (Ein: die Betriebsart vor dem Aus, sonst automatisch).
- Jede Änderung liest zuerst Betriebsart, Saison, Regelungsart und
  Umschaltung neu; hat sich etwas geändert, wird nichts gesendet. Ohne
  aktuelle Lesung der Umschaltung wird ebenfalls nichts gesendet. Schlägt
  eine Lesung der Umschaltung nur vorübergehend fehl (keine Antwort
  rechtzeitig, ein Serverfehler oder ein Ratenlimit), bleibt ihr letzter Wert
  innerhalb seiner Gültigkeitsdauer sichtbar, wie bei den Sensoren. Nach
  einer nicht bestätigten Änderung, oder solange das Gateway die Lesung der
  Umschaltung ablehnt (zum Beispiel „nicht gefunden“), zeigt das Thermostat
  keine Betriebsart, bis die Umschaltung wieder gelesen ist, höchstens für
  die Gültigkeitsdauer ihrer letzten Lesung; eine als nicht verwendet gemeldete Umschaltung, oder eine
  ohne gültige Lesung nach dieser Dauer, entscheidet nichts, und die
  Betriebsart wird wie bisher gezeigt.
- Nach einer bestätigten Änderung der Umschaltung (auch in der Auswahl) wird
  der Status des Kreises etwa fünf Sekunden später neu gelesen.

Ich habe das nur mit simulierten Antworten getestet; erwartet, an keiner
echten Anlage getestet. Rückmeldungen sind willkommen.

### Heiz- und Kühlsaison

Das Thermostat folgt der Saison des Kreises. Sie kommt aus
dem eigenen Paar `currentSuWiMode` und `heatCoolMode` des Kreises:

| `currentSuWiMode` | `heatCoolMode` | Saison |
| --- | --- | --- |
| `cooling` | `cool`, `heatCool` oder nicht gemeldet | Kühlen |
| `forced` | `cool` | Kühlen |
| `forced` | `heat`, `heatCool` oder nicht gemeldet | Heizen |
| `off` | beliebig | Ruhe (Heizseite) |
| `idle` (nur iCom-Gateways) | beliebig | Ruhe (Heizseite) |
| nicht gemeldet | `heat`, `heatCool` oder nicht gemeldet | Heizen |
| alles andere, etwa `cooling` mit `heat` | | unklar |

Die zentrale Saisonumschaltung (`/system/seasonOptimizer/mode`,
`/system/globalSeasonOptimizer/currentMode`) entscheidet nicht über die
Saison eines Kreises; eine ungültige oder unbekannte Lesung davon macht die
Saison aber weiter unklar, und sie wird vor jeder Änderung neu gelesen.
Solange die Saison unklar ist, bleibt das Thermostat mit Betriebsart, Ziel und
Raumtemperatur sichtbar, bietet aber keine Änderung an (`write_lock`
`season`); eine Änderung wird mit einer Meldung abgelehnt, die die Saison
nennt. Das Thermostat schreibt nie die zentrale Saisonumschaltung
(`seasonOptimizer/mode`); die Sommer-/Winterumschaltung eines Kreises
(`suWiSwitchMode`) schreibt es nur, um einen Kreis ohne „Aus“ in der
Betriebsart aus- und wieder einzuschalten (siehe
[oben](#einen-kreis-mit-seiner-sommer-winterumschaltung-ausschalten)).

- **K30/K40-Gateways, Kühlen.** An K30/K40-Gateways folgt das
  Heizkreis-Thermostat der Saison des Kreises wie die App HomeCom Easy:
  Solange der Kreis kühlt und eine Kühl-Betriebsart meldet
  (`cooling/operationMode`, schreibbar mit mindestens zwei bekannten
  Optionen), zeigt und bedient es die Kühlseite (Attribut
  `circuit_side: cooling`): aus, kühlen (`manual`) und automatisch, soweit
  angeboten. Im Kühlbetrieb ist das Ziel der Kühl-Sollwert
  (`cooling/roomTempSetpoint`, mit seinen gemeldeten Grenzen; das kleinste
  Ziel liegt über seinem Aus-Wert 0), außer der Kreis kühlt ohne
  Raumtemperaturregelung (`cooling/controlType` `constant` in beliebiger
  Schreibweise, dann kein Ziel).
  Im Automatikbetrieb ist das Ziel die Kühlstufe
  (`cooling/temperatureLevels/on`), solange sie schreibbar ist, sonst wird sie
  nur angezeigt. Ein vorübergehendes Kühlziel gibt es nicht. Heizbetrieb wird
  auf der Kühlseite abgelehnt; eine Automation, die im Sommer
  `hvac_mode: heat` setzt, bekommt dort also eine Ablehnung. Eine
  Kühl-Betriebsart, die nicht schreibbar ist oder nur eine Option anbietet,
  erscheint ohne Änderungsmöglichkeit (`write_lock` `mode`). Jede Änderung
  liest Saison, Regelungsarten und Kühl-Betriebsart zuerst neu, sendet eine
  Anfrage und bestätigt sie durch Rücklesen; hat sich die Seite seit der
  Anzeige geändert, wird nichts gesendet. Das Schreiben der Kühlseite ist
  erwartet, an keiner echten Anlage getestet.
- **Gateway-Update für das Kühlen nötig.** Bekommt die Erkennung eines
  K30/K40-Gateways für die Kühl-Regelungsart eines Kreises
  (`cooling/controlType`) 404 und für seine Kühl-Betriebsart
  (`cooling/operationMode`) 500, ist die Gateway-Firmware für das Kühlen
  dieses Kreises zu alt: Wie die App nennt eine Reparaturmeldung die Kreise
  und bittet um ein Gateway-Update, die Diagnosedaten zeigen sie
  (`cooling_gateway_update`). Es wird nichts geschrieben und kein Update
  gestartet; die Meldung verschwindet nach einer Erkennung ohne diese
  Antwort. Erwartet, an keiner echten Anlage getestet.
- **MID-Regler, Kühlen.** An einer Anlage, deren Komponentenliste einen
  MID-Regler nennt (`Id` 158), kühlt ein kühlender Kreis ohne gemeldete
  Kühl-Betriebsart in der Betriebsart manuell: Das Thermostat zeigt die
  Kühlseite mit dem Kühl-Sollwert als Ziel und schreibt nur diesen Sollwert,
  nie eine Betriebsart. Eine gemeldete Kühl-Betriebsart, die nur gerade nicht
  aktuell ist (ein fehlgeschlagenes Lesen), gilt nicht als fehlend: Die
  Kühlseite bleibt gesperrt, bis sie wieder gelesen wird. Ein ruhender Kreis
  einer solchen Anlage, der nur Kühlen kann (`heatCoolMode` `cool`), zeigt
  ebenfalls seine Kühlseite.
  Erwartet, ungetestet: Eine solche Anlage wurde noch nicht beobachtet.
- **K30/K40-Gateways, Kühlen ohne Kühl-Betriebsart.** Die Heizseite bleibt
  bedienbar (Betriebsart und manueller Sollwert), mit dem Attribut
  `season: cooling` als Hinweis; ein vorübergehender Sollwert im
  Automatikbetrieb wird nicht angeboten, solange der Kreis kühlt. Regler, die
  beim Kühlen keine Heizseite haben, werden noch nicht gesondert erkannt, daher
  kann die Heizseite auch dort angeboten bleiben.
- **iCom-Gateways, Kühlen.** An iCom-Gateways bleibt das Thermostat beim
  Kühlen nur lesend, wie in der App MyDevice: Es zeigt die Kühlseite
  (Betriebsart und Kühl-Sollwert), wenn der Kreis sie meldet, sonst seine
  Heizwerte, mit `write_lock` `season`; jede Änderung wird vor jeder Anfrage
  abgelehnt.
- **iCom-Gateways, Sommer.** Der Heiz-/Kühlstatus kennt den Sommerzustand
  `idle` (angezeigt als „Sommerbetrieb“), und das Thermostat bleibt darin
  bedienbar. Ob iCom-Gateways diesen Wert über die Cloud melden, ist an einer
  echten Anlage noch nicht bestätigt.

Die Einzelsteuerungen der Kühlseite (Kühl-Betriebsart, Kühl-Sollwert,
Kühlstufe) bleiben verfügbar und sind standardmäßig aktiviert. Auch eine im
Sommer eingerichtete Installation bekommt das Thermostat.

Die automatisierten Tests enthalten einen vollständigen Browserdurchlauf
mit Home Assistant und einer simulierten Anlage. Dabei werden wiederholtes
Übernehmen, der Erhalt fehlerhafter Eingaben, unbestätigte Schreibversuche
und die Wiederherstellung durch reguläre Abfragen geprüft.
Ich habe den Bedienungsdialog am ersten Heizkreis einer realen Anlage im
manuellen Betrieb geprüft. Die Änderung von 19,0 auf 18,5 °C wurde durch
Rücklesen an der Anlage sowie durch Einzelregler und Klimaentität bestätigt;
danach habe ich über die Plus-Schaltfläche der Klimaentität wieder 19,0 °C
eingestellt. Die Hersteller-App zeigte beide Werte. Betriebsartenwechsel,
andere Kreise und andere Anlagen sind damit nicht bestätigt.

### Klimaentitäten der Heizkreise in HomeKit

Die HomeKit-Bridge von Home Assistant zeigt eine Klimaentität mit zwei
Temperaturen: aktuelle Temperatur und Zieltemperatur. Auf einer Anlage ohne
Raumfühler können zwei Dinge falsch aussehen; beides liegt an der Behandlung
der Werte durch die Bridge, nicht an einer Lesung des Geräts.

- **21 Grad als aktuelle Temperatur.** Ein Heizkreis meldet eine aktuelle
  Temperatur nur, wenn der Regler dafür eine Raumtemperatur hat
  (`roomtemperature`). Ohne sie meldet die Klimaentität keine, wie es Home
  Assistant erwartet. Soweit ich es aus der HomeKit-Integration lese, behält
  die Bridge dann einen festen Startwert von 21 Grad für die aktuelle
  Temperatur; die große Zahl auf der Kachel ist dieser Platzhalter. Das Ziel
  auf der Kachel ist das echte. Ich fülle die aktuelle Temperatur nicht mit
  Vorlauf- oder Außentemperatur, weil beides keine Raumtemperatur ist. Die
  Kachel auszublenden ist eine Einstellung der Bridge, nicht dieser
  Integration.
- **Ziel in der Nacht.** Im Automatikbetrieb ist das Ziel der Sollwert, den
  der Regler gerade anwendet (Tag, Nacht oder Absenkung laut Programm). Ein
  Kreis, den der Regler in dieser Zeit als ausgeschaltet meldet (sein
  erklärter Aus-Wert, siehe oben), hat in Home Assistant kein Ziel.
  Soweit ich es lese, behält die Bridge dann das letzte Ziel, daher kann
  HomeKit nachts weiter den Tageswert zeigen.

Beobachtet in der Diagnose und den Screenshots einer Gasheizungsanlage eines
Nutzers; mit einer Bridge bei mir nicht getestet.

### Heizkreis-Einstellungen: Sommer/Winter, Kühlen und Temperaturstufen

Ein Heizkreis erhält diese Einstellungen als Zahlen- und
Auswahlentitäten (Kategorie Konfiguration) und als Zeilen im
Bedienungsdialog, wenn der Kreis sie schreibbar und mit Grenzen oder
Optionen meldet. Ich habe sie nur mit
simulierten Daten in automatisierten Tests geprüft; sie sind **erwartet,
aber an einer echten Anlage ungetestet**. Rückmeldungen sind willkommen.

| Einstellung | Pfad | Entität | Standardmäßig aktiv |
| --- | --- | --- | --- |
| Sommer-/Winterumschaltung | `suWiSwitchMode` | Auswahl | ja |
| Heizgrenze Außentemperatur | `suWiThreshold` | Zahl | ja |
| Kühlen: Raum-Solltemperatur | `cooling/roomTempSetpoint` | Zahl | ja |
| Kühlen: Außentemperaturgrenze | `cooling/outdoorThreshold` | Zahl | ja |
| Abwesenheitstemperatur | `awayTemperature` oder `temperatureLevels/awayTemperature` | Zahl | ja |
| Kühltemperatur | `cooling/temperatureLevels/on` | Zahl | ja |
| Heiztemperatur, Absenktemperatur | `temperatureLevels/comfort2`, `eco` | Zahl | ja |

- **Sommer-/Winterumschaltung** eines Kreises (iCom/KM200-Gateways, manche
  K30/K40-Gateways): Die
  Optionen sind die vom Kreis angebotenen Codes aus `automatic`
  (Automatisch), `forced` (Nur Heizbetrieb), `cooling` (Nur Kühlbetrieb)
  und `off` (Aus); andere Codes werden ausgelassen. Die
  zentrale Saisonumschaltung einer K40 bleibt unverändert (siehe
  [Saisonumschaltung](season-switching.de.md)). Nach dem Wechsel auf „Nur
  Kühlbetrieb“ folgt das Thermostat des Kreises der Kühlsaison (siehe
  [Heiz- und Kühlsaison](#heiz--und-kühlsaison)). Ein unbekannter aktueller Code lässt die Auswahl bestehen und wird
  als unbekannt angezeigt; wählbar sind nur bekannte angebotene Codes.
- **Heizgrenze und Kühlschwelle:** die Außentemperaturen, bei denen das Heizen
  endet und das Kühlen beginnt. Wirksam sind sie nur im Modus Automatisch; ich
  lasse sie in jedem Modus schreibbar. Die Kühlschwelle gibt es nur, solange
  die Sommer-/Winterumschaltung des Kreises Kühlen anbietet. Sie heißen nach
  ihrem Wert, *Heizgrenze Außentemperatur* und *Kühlen:
  Außentemperaturgrenze*, ebenso die zentralen Schwellen unten
  (*Heizgrenze Außentemperatur* und *Kühlbeginn Außentemperatur*) und die
  Schwelle eines Raumregler-Kreises; die Entitäts-IDs folgen
  diesen Namen. Die Kühlschwelle der Kühleinstellungen heißt wie die
  anderen Kühleinstellungen, damit sie sich von der Kühlschwelle neben der
  Heizgrenze unterscheidet (`suWiCoolingThreshold`, *Kühlbeginn
  Außentemperatur*, unten), falls ein Kreis beide meldet.
- **Kühl-Sollwert:** die Raum-Solltemperatur der Kühlung (nur Wärmepumpen mit
  Kühlung). 0 bedeutet „aus“ und wird nie geschrieben; meldet der Kreis ein
  Minimum von 0 oder darunter, ist der kleinste angebotene Wert der erste
  Rasterwert über 0. Ohne gemeldete Grenzen gibt es keine Entität.
- **Temperaturstufen:** Bedient werden nur die vier bekannten
  Stufen: Heizen (`comfort2`), Absenken (`eco`), Abwesend (`awayTemperature`)
  und Kühlen (`on`). Eine Stufe mit anderem Namen bleibt ein Messwert; die
  Diagnose zählt solche Namen, ohne sie zu zeigen. Eine Stufe ohne Wert
  erhält keine Entität. Der Wert einer Stufe gilt für alle Schaltpunkte der
  Wochenprogramme, die diese Stufe verwenden.
- **Raster:** der vom Kreis gemeldete Schritt, sonst 1,0 für die Schwellen
  und 0,5 für die Temperaturen, gezählt ab dem gemeldeten Minimum. Ein Wert
  neben dem Raster oder außerhalb der Grenzen wird abgelehnt, nicht
  gerundet.
- **Einheiten:** Eine Temperatureinstellung (Heizgrenze, Kühl-Sollwert und
  Kühlschwelle, Heiz-, Absenk-, Abwesenheits- und Kühlstufe) ohne oder mit
  leerer Einheit zählt in °C; eine andere Einheit als °C oder °F erhält keine
  Steuerung.
- **Schreibregeln:** Jede Änderung liest die Regelungsart des Kreises, die
  Einstellung selbst und die Einstellungen, von denen sie abhängt, in einer
  Anfrage direkt vor dem einen Schreiben erneut an der Anlage: die
  Sommer-/Winterumschaltung für die beiden Schwellen, die anderen Stufen für
  Heiz-, Absenk- und Abwesenheitsstufe. Hat sich davon etwas seit der
  Anzeige geändert, wird nichts gesendet. Heiz- und Absenkstufe begrenzen
  sich gegenseitig (das Minimum der Heizstufe folgt der Absenkstufe und
  umgekehrt); die Grenzen beim Schreiben einer Stufe stammen deshalb aus
  dieser frischen Lesung. Danach wird der Wert durch Rücklesen
  bestätigt und nie erneut gesendet.
- **Sperren:** Mit der Regelungsart `ISRC` (ein Raumregler führt den Kreis)
  wird keine dieser Einstellungen geändert. Mit der
  Regelungsart `constants` wird keine Temperaturstufe geändert. Eine als
  nicht verfügbar gemeldete Einstellung erhält keine Steuerung, eine als
  nicht genutzt gemeldete lehnt Änderungen ab.
- **HMI800 HP Light:** An einem iCom-Gateway, dessen Komponentenliste diesen
  Regler nennt (`Id` 240), bietet ein Heizkreis keine Programmauswahl
  (`activeSwitchProgram`, auch keine Freigabe von Programm B), keine Steuerung seiner Heiz- und Absenkstufe
  (`comfort2`, `eco`) und kein Bearbeiten seiner Wochenprogramme an, auch
  nicht über die Aktion `set_switch_points`. Die Anzeigen bleiben.
  Warmwasser-Stufen und -Programme bleiben änderbar. Wie in der App bietet ein
  Warmwasserkreis seine Betriebsart `ownprogram` und ein Heizkreis seine
  Betriebsart `auto` nicht an (im Auswahlfeld und im Thermostat); eine
  Betriebsart, die gerade aktiv ist, bleibt sichtbar. Erwartet, an keiner
  echten Anlage getestet.
- **Raumregler:** Die Kreise eines TC100.2 oder CT200 behalten ihre eigenen
  Einstellungen (siehe [Raumregler](room-controllers.md)); für sie entsteht
  keine dieser Entitäten.
- **Erst nach der Raumregler-Prüfung:** Diese Einstellungen entstehen, werden
  angeboten und geschrieben erst, nachdem eine abgeschlossene Erkennung eine
  eindeutige Antwort darauf erhielt, ob das Gateway ein Raumregler ist
  (Zonenliste und Produkttyp). Bis dahin, etwa solange ein Serverfehler das
  offenlässt, warten sie; ein spät erkannter Raumregler zeigt sie so nie, auch
  nicht kurz.

### Boost, Kühlbetriebsart und weitere Heizkreis-Einstellungen

Ein Heizkreis erhält diese weiteren Einstellungen als
Schalter-, Zahlen- und Auswahlentitäten (Kategorie Konfiguration) und, soweit
sie einen Kreis betreffen, als Zeilen im Bedienungsdialog. Sie sind
**standardmäßig aktiviert**, außer der Fenster-offen-Erkennung eines
Kreises, die keine mir bekannte Anlage meldet und die deaktiviert bleibt.
Jede entsteht nur, wenn das Gateway ihren Pfad als schreibbar meldet (und mit den unten genannten Angaben), und ist **erwartet,
aber an einer echten Anlage ungetestet**; geprüft nur mit simulierten Daten
in automatisierten Tests. Rückmeldungen sind willkommen. Meldet das Gateway
einen Pfad nicht, gibt es keine Entität. Jede Änderung liest die Einstellung
direkt vor ihrem einen Schreibvorgang am Gerät neu, sendet eine Anfrage und
wird durch Zurücklesen bestätigt; nichts wird erneut gesendet.

| Einstellung | Pfad | Entität | Bedingung |
| --- | --- | --- | --- |
| Boost | `boostMode` | Schalter | die gemeldete Liste ist genau `on` und `off`, oder es gibt keine Liste und der aktuelle Wert ist `on` oder `off` |
| Boost-Dauer | `boostDuration` | Zahl | Minimum und Maximum, eine Zeiteinheit |
| Boost-Temperatur | `boostTemperature` | Zahl | Minimum und Maximum; nicht bei einer Anlage mit Wärmepumpe |
| Kühlen: Betriebsart | `cooling/operationMode` | Auswahl | die gemeldeten Betriebsarten `off`, `manual`, `auto` (mindestens zwei; eine unbekannte aktuelle wird als unbekannt angezeigt) |
| Sollwertoptimierung | `setpointOptimization` | Schalter | die gemeldete Liste ist genau `on` und `off`, oder es gibt keine Liste und der aktuelle Wert ist `on` oder `off`; eine Liste aus genau `yes` und `no` ergibt denselben Schalter (`yes` ist an, geschrieben wird der gemeldete Wert) |
| Fenster-offen-Erkennung | `openWindowDetection/enabled` | Schalter | nur, wenn der Pfad gefunden wird |
| Heizgrenze Außentemperatur (zentral) | `/system/seasonOptimizer/heatingThreshold` | Zahl | Minimum und Maximum |
| Kühlbeginn Außentemperatur (zentral) | `/system/seasonOptimizer/coolingThreshold` | Zahl | nur, wenn der Pfad gefunden wird, mit Grenzen |
| Kühlbeginn Außentemperatur (Kreis) | `suWiCoolingThreshold` | Zahl | nur, wenn der Pfad gefunden wird, mit Grenzen |

- **Schalter ohne Liste:** Ein Gateway, das für einen Schalter keine
  `allowedValues` und einen aktuellen Wert `on` oder `off` meldet, erhält
  den Schalter mit diesen beiden Werten. Andere gemeldete Werte werden nie als
  ein oder aus genommen; die Diagnose führt sie auf
  (`switch.other_advertised_options`).
- **Boost:** Der Schalter startet und beendet den Boost des Kreises; Dauer
  und Temperatur sind eigene Zahlen. Die Restzeit bleibt ein Messwert. Ein
  Raumregler (TC100.2, CT200) hat einen eigenen Boost (siehe
  [Raumregler](room-controllers.md)); dort bleiben diese Pfade Messwerte und
  keine dieser Entitäten entsteht.
- **Kühl-Betriebsart:** die Betriebsart der Kühlung des Kreises, dieselbe Art
  Auswahl wie beim Heizbetrieb. Angeboten werden nur die Codes `off`,
  `manual` und `auto`; ein anderer gemeldeter Code wird weggelassen. Soweit
  ich weiß, hat bisher nur eine Anlage mit Kühlung diesen Pfad gemeldet; die
  Liste konnte ich daher an nur einem Gateway prüfen. Der Messwert
  *Heiz-/Kühlbetrieb* (`heatCoolMode`) bleibt ein reiner Sensor.
- **Namen:** Die Kühlpfade eines Kreises haben eigene Namen („Kühlen:
  Betriebsart“, „Kühlen: Regelungsart“, „Kühlen: Manueller Sollwert“,
  „Kühlen: Vorübergehender Raum-Sollwert“) in allen Sprachen, damit sie nicht
  wie eine zweite Betriebsart, Regelungsart oder ein zweiter Sollwert
  desselben Kreises aussehen. Die Regelungsart der Kühlung
  (`cooling/controlType`) ist ein reiner, deaktivierter Sensor.
- **Saison-Schwellen:** Die Heizgrenze der zentralen Saisonumschaltung ist
  eine Zahl; die beiden Kühlschwellen gibt es nur an einem Gateway, das sie
  meldet (keine mir bekannte Diagnose tut das), und sie werden nie geraten.
- **Raumregler:** Die Kreise eines Raumreglers behalten ihre Verträge; die
  Kreis-Einstellungen dieser Tabelle entstehen für sie nicht. Wie die anderen
  allgemeinen Kreis-Einstellungen warten sie auf die oben beschriebene
  Raumregler-Prüfung.
- Die Diagnose zählt je Funktion die gefundenen Pfade, die schreibbaren und
  die mit Liste oder Grenzen (siehe [Diagnose](diagnostics.de.md)).

### Heizkurve, Raumeinfluss und Regelungsart eines Kreises

Ein Heizkreis ohne Raumregler erhält diese Einstellungen,
wo das Gateway sie als schreibbar meldet. Ein iCom-Gateway meldet die
Heizkurve und den Raumeinfluss eines Kreises mit Grenzen; bei einem
witterungsgeführten Kreis ohne Raumfühler ist die Heizkurve oft die einzige
Einstellung, die die Wärme verändert. Sie sind **erwartet, aber an einer
echten Anlage ungetestet**; geprüft nur mit simulierten Daten in
automatisierten Tests. Rückmeldungen sind willkommen.

| Einstellung | Pfad | Entität | Standard | Bedingung |
| --- | --- | --- | --- | --- |
| Heizkurve Fußpunkt | `heatCurveMin` | Zahl | aktiviert | schreibbar, Minimum und Maximum, eine Temperatureinheit |
| Heizkurve Endpunkt | `heatCurveMax` | Zahl | aktiviert | schreibbar, Minimum und Maximum, eine Temperatureinheit |
| Raumeinfluss | `roomInfluence` | Zahl | aktiviert | schreibbar, Minimum und Maximum; Einheit K, keine oder °C; 0 ist „aus“ (kein Raumeinfluss), auch unter dem Minimum, und wird nur innerhalb der Grenzen geschrieben |
| Regelungsart | `controlType` | Auswahl | **deaktiviert** | schreibbar, mindestens zwei gemeldete Werte außer `ISRC` |

- **Grenzen und Schritte:** Grenzen und Schrittweite kommen vom Gateway;
  ohne Schrittweite ganze Grad, gezählt ab dem Minimum. Ein Wert neben dem
  Raster oder außerhalb der Grenzen wird abgelehnt, nicht gerundet.
- **Reihenfolge der Heizkurve:** Der Fußpunkt liegt nie über dem Endpunkt
  (gleich ist erlaubt). Jede Änderung liest den anderen Punkt in derselben
  Anfrage neu; ein Wert, der ihn überschreiten würde, wird mit einer Meldung
  abgelehnt, und nichts wird gesendet. Ohne aktuellen Wert des anderen
  Punkts wird ebenfalls nichts gesendet. Sollen beide Punkte aneinander
  vorbei, ändere zuerst den, der die Reihenfolge wahrt; der
  Bedienungsdialog prüft den ganzen Entwurf und schreibt beide Punkte
  selbst in dieser Reihenfolge.
- **Raumeinfluss:** wie stark die Raumtemperatur die Vorlauftemperatur
  korrigiert, als Temperaturdifferenz (in K angezeigt, auch wo das Gateway
  °C meldet, ohne Temperatur-Geräteklasse). Er wirkt nur, wo der Regler den
  Raum misst.
- **Regelungsart:** standardmäßig deaktiviert, weil sie ändert, wie der
  Regler den Kreis führt (zum Beispiel witterungsgeführt oder
  raumtemperaturgeführt). Die Auswahl bietet die Werte an, die das Gateway
  meldet; bekannte sind wie beim Messwert übersetzt, andere erscheinen wie
  gemeldet. Die Einzelraumregelung (`ISRC`) wird nie angeboten oder
  geschrieben: Sie braucht einen Raumregler mit seinen Zonen und würde hier
  jede Kreis-Einstellung sperren. Ein Kreis, der mit `ISRC` läuft, behält
  sie. Nach einer bestätigten Änderung folgen die Klimaentität und die
  Kreis-Einstellungen sofort der neuen Regelungsart: `constants` macht die
  Klimaentität schreibgeschützt, eine andere Regelungsart macht sie wieder
  bedienbar. Im Bedienungsdialog steht die Regelungsart nicht.
- **Schreibregeln:** Wie bei den anderen Kreis-Einstellungen liest jede
  Änderung die Einstellung, die Regelungsart und bei einem Punkt der
  Heizkurve den anderen Punkt direkt vor ihrem einen Schreibvorgang in einer
  Anfrage neu und wird durch Zurücklesen bestätigt. Ein abgelehnter
  Schreibvorgang, eine Zeitüberschreitung oder ein Zurücklesen ohne den
  neuen Wert ergibt eine Fehlermeldung, und nichts wird erneut gesendet;
  während einer Cloud-Pause wird nichts gesendet. Ein Kreis, den ein
  Raumregler führt (`ISRC`), lehnt diese Änderungen ab.
- **Messwerte:** Die Sensoren dieser Pfade behalten ihre Entitäts-IDs; neben
  der Steuerung trägt ihr Name „(Status)“.
- **Raumregler:** Die Kreise eines TC100.2 oder CT200 behalten ihre eigenen
  Heizkurven-Einstellungen (siehe [Raumregler](room-controllers.md)); keine
  dieser Entitäten entsteht für sie. Wie die anderen allgemeinen
  Kreis-Einstellungen warten sie auf die oben beschriebene
  Raumregler-Prüfung.

### Flüstermodus, Leiser Betrieb und Pool

Meldet das Gateway die folgenden Pfade als schreibbar und mit den genannten
Angaben, bietet die Integration diese weiteren Steuerungen an. Sie sind
**standardmäßig aktiviert**; sie werden nur angelegt, wenn das Gateway sie
meldet; ohne den Pfad entsteht nichts. Alle außer dem Schalter
für die Poolheizung erscheinen bei den Konfigurationsentitäten des Geräts; der
Schalter für die Poolheizung ist ein gewöhnliches Bedienelement.

- **Flüstermodus: Leistungsreduzierung** (`/system/silentMode/powerReduction`),
  ein ganzzahliger Prozentwert innerhalb der Grenzen, die das Gateway meldet
  (beide zwischen 0 und 100). Ohne eine vom Gateway gemeldete Schrittweite
  geht der Wert in Schritten von 10. Der Flüstermodus selbst (*Flüstermodus*,
  eine Auswahl aus *Aus*, *Automatisch* und *Ein*) ist eine eigene Entität.
  Die App HomeCom Easy zeigt den Flüstermodus in Deutschland, Österreich,
  der Schweiz und Luxemburg nicht; die Integration bietet ihn überall an, wo
  das Gateway ihn meldet, in jedem Land.
- **Flüstermodus: Startzeit** und **Flüstermodus: Endzeit**
  (`/system/silentMode/startTime` und `stopTime`), Zahlen in Minuten mit den
  Grenzen, die das Gateway meldet (innerhalb eines Tages); ohne gemeldete
  Grenzen von 0 bis 1425 (23:45), wie die App. Jede Schreibweise von Minuten
  zählt, in beliebiger Groß- und Kleinschreibung und auch ohne Einheit; eine
  andere Einheit (zum Beispiel Stunden) erhält keine Steuerung. Die Steuerung
  zeigt und schreibt die Minuten so, wie das Gateway sie meldet. Ohne eine vom Gateway
  gemeldete Schrittweite gehen die Zeiten in Schritten von 15 Minuten.
  Eine Zeit-Entität gibt es bewusst nicht. Ihre nur lesenden Sensoren
  (standardmäßig deaktiviert) zeigen wie der der Startzeit der thermischen
  Desinfektion (`/dhwCircuits/{dhw}/tddayTime`) die Minuten nach Mitternacht
  als Uhrzeit (`HH:MM`, zum Beispiel 22:15) mit dem Attribut
  `minutes_after_midnight`; ein Wert außerhalb eines Tages oder in einer
  anderen Einheit als Minuten (zum Beispiel Stunden) zeigt unbekannt.
- **Leiser Betrieb: Betriebsart** (`/system/lowNoise/mode`), ein Auswahlfeld
  über die Werte, die das Gateway auflistet (mindestens zwei, der aktuelle
  darunter), und **Leiser Betrieb: Dauer** (`/system/lowNoise/duration`), eine
  Zahl in der Einheit, die das Gateway meldet (Sekunden, Minuten oder
  Stunden), mit ihren Grenzen. Die Werte der Betriebsart werden so gezeigt,
  wie das Gateway sie benennt. Wie in der App schreibt ein Start des leisen
  Betriebs (jede bestätigte Betriebsart außer `inactive`) direkt nach der
  bestätigten Betriebsart die vor der Änderung angezeigte Dauer noch einmal,
  damit die eingestellte Dauer gilt, auch wenn das Gateway sie mit der neuen
  Betriebsart zurücksetzt; die Dauer wird einmal gesendet und zurückgelesen.
  Lässt sie sich nicht speichern, bleibt die Betriebsart gesetzt und eine
  Benachrichtigung weist darauf hin (dann die Dauer prüfen). Beenden
  (`inactive`) schreibt nur die Betriebsart.
- **Pool-Solltemperatur** der Wärmequelle
  (`/heatSources/poolSetpointTemperature`) mit den Grenzen und der Schrittweite,
  die das Gateway meldet (ohne gemeldete Schrittweite in Schritten von 0,5 °C,
  wie das Poolziel unter `/pool`), und **Pool-Betriebsart**
  (`/pool/additionalHeater/poolMode`), ein Auswahlfeld über die Werte, die das
  Gateway auflistet (mindestens zwei, der aktuelle darunter). Ziel und Schalter
  unter `/pool` bleiben eigene Entitäten.
- **Poolheizung** an einem iCom-Gateway (`/heatSources/poolStatus`), ein
  Schalter, der `on` oder `off` schreibt, standardmäßig
  aktiviert. Er
  entsteht nur, wenn das Gateway den Poolstatus als beschreibbar mit genau
  diesen beiden Werten meldet oder ganz ohne Werteliste, während der aktuelle
  Wert `on` oder `off` ist (eine Liste mit einem anderen Wert ergibt keinen
  Schalter); der Sensor für den Poolstatus bleibt. An anderen
  Gateways bleibt dieser Pfad ein Messwert.

Jede Änderung liest die Einstellung zuerst vom Gateway, sendet genau eine
Anfrage und liest sie zurück; eine Änderung wird nicht erneut gesendet. Keine
uns bekannte Anlage meldet die Pfade für Leisen Betrieb und Pool, und die
Minuten des Flüstermodus-Zeitfensters wurden an nur einer Anlage gesehen. Das
alles ist erwartet, an einer echten Anlage aber ungetestet.

<!-- site:system-de -->

### Gateway-Werte: Update und Uhr

Zur Diagnose, nur lesend und standardmäßig deaktiviert: **Automatische
Updates** (`/gateway/update/enabled`), **Letzte Update-Prüfung** (`lastCheck`)
und **Letztes Update** (`lastUpdate`) als Texte, genau wie das Gateway sie
meldet, sowie **LED-Abschaltzeit** (`/gateway/leds/inactivityTimeout`, eine
Zahl, wie das Gateway sie meldet; die Integration fragt diesen Pfad einmal
ab, ein Gateway ohne ihn antwortet, dass er nicht existiert). Wo das Gateway
die LED-Abschaltzeit als beschreibbar meldet, ist sie auch eine Zahl
(*Konfiguration*, standardmäßig deaktiviert) in den Grenzen und Schritten, die
das Gateway meldet, 0 bis 180, wo es keine meldet, mit der Einheit nur wie
gemeldet; eine Änderung wird frisch gelesen, einmal als ganze Zahl gesendet
und zurückgelesen (erwartet, ungetestet). Ein weiterer
Sensor, **Uhrabweichung des Gateways (berechnet)**, zeigt in Sekunden, wie
weit die Zeit des Gateways (`/gateway/DateTime`) beim Empfang des Wertes von
der Zeit von Home Assistant abweicht; positiv heißt, das Gateway geht vor. Ein
Wert ohne Zeitzone wird als Ortszeit der Anlage gelesen. Würde das Gateway
eine andere Konvention verwenden, zeigte der Wert ein Vielfaches ganzer
Stunden. Nichts davon schreibt.

Wo das Gateway seine Zeitzone (`/gateway/tzInfo/timeZone`) als beschreibbar
meldet, wählt die Auswahl **Zeitzone** (*Konfiguration*, standardmäßig
deaktiviert) sie aus: aus den Werten, die das Gateway auflistet, sonst aus
den Zeitzonennamen, die Home Assistant kennt. Eine Auswahl schreibt den Namen
einmal als Text und liest ihn zurück; Urlaube, Zeitprogramme und Protokolle
des Gateways lesen ihre Zeiten dann sofort in der neuen Zone. Nur über die
Cloud; erwartet, ungetestet. Das Starten eines angebotenen Gateway-Updates und
das Schalten der automatischen Updates beschreibt
[Firmware-Update](entities.de.md#firmware-update).

Die Aktion **Gateway-Uhr stellen** (`bosch_buderus_heating.set_gateway_clock`)
stellt Datum und Uhrzeit des Gateways auf die aktuelle Zeit von Home
Assistant, nur wenn du sie aufrufst; automatisch
wird die Uhr nie gestellt. Unter **Gerät** wählst du das Gerät des Gateways,
**Bestätigen** muss eingeschaltet sein. Die Aktion ist erwartet, an keiner echten Anlage
getestet. Sie sendet nichts, wenn

- das Gateway seine Uhr (`/gateway/DateTime` oder `/gateway/dateTime`, an
  einem Raumregler auch `/gateway/time/current`) nicht als beschreibbar
  meldet;
- eine frische Lesung direkt vor der Änderung nicht genau Datum und Uhrzeit
  ohne Zeitzone ist, etwa `2026-11-24T10:00:00` (ein Versatz wie `+01:00`
  oder ein angehängter Wochentag wird abgelehnt). Ein Raumregler ist die
  Ausnahme (*erwartet, an keiner echten Anlage getestet*): Seine Uhr wird
  genau in der Form geschrieben, in der sie gelesen wurde, mit Versatz und
  Wochentag, wo die Lesung sie hat (etwa `2026-11-24T10:00:00+01:00 Tu`); ein
  Wochentag, der nicht zum Datum passt, oder jede andere Form wird abgelehnt.
  Sein Blatt `DateTime` wird vor `/gateway/time/current` verwendet;
- die Uhr um fast genau ganze Stunden abweicht (mindestens 59 Minuten und
  höchstens 2 Minuten von einer vollen Stunde entfernt): Das Gateway nutzt dann
  vermutlich eine andere Zeitkonvention, und eine falsche würde alle
  Zeitprogramme um Stunden verschieben;
- **Bestätigen** ausgeschaltet ist.

Bei mehreren Gateway-Geräten laufen diese Prüfungen (außer der frischen
Lesung) zuerst für jedes Gerät; scheitert eine, endet die
Aktion, bevor eine Uhr gestellt wird.

K30/K40-Gateways melden ihre Uhr als nur lesbar; dort antwortet die Aktion,
dass die Uhr nicht beschreibbar ist, und sendet nichts. Mit Firmware 16.00.01
melden sie auch die Systemzeit (`/system/dateTime`) als nur lesbar und
nennen einen Status der Internetzeit (`/gateway/internetTimeStatus`), den
die Cloud verweigert. Die Integration liest die Uhren nur und schreibt sie
nie; der verweigerte Status ergibt keinen Reparaturhinweis; mit dem lokalen
Zugang ist er eine deaktivierte Diagnose-Entität (*Status Internetzeit*).

Gesendet wird die Ortszeit von Home Assistant in seiner Zeitzone in derselben
Form, genau einmal, danach wird zurückgelesen; die Uhr gilt als gestellt, wenn
sie dann höchstens 60 Sekunden abweicht. Lehnt das Gateway die Anfrage ab,
wurde nichts geändert und nichts zurückgelesen; nach einer Anfrage ohne
Antwort entscheidet nur das Zurücklesen. Nichts wird erneut gesendet. Mit
**Nur prüfen** liest und prüft die Aktion die Uhr und antwortet mit der Zeit,
die sie stellen würde, und der aktuellen Abweichung, ohne zu senden. Die
Antwort einer Änderung enthält die Abweichung vorher und nachher in Sekunden.
Ein Gateway, das seine Uhr selbst abgleicht, kann sie später wieder ändern.
In der Stunde, die beim Ende der Sommerzeit doppelt vorkommt, wird eine Zeit
ohne Zone in der Lesart genommen, die näher an der Zeit von Home Assistant
liegt; eine richtig gehende Uhr wird dort also nicht abgelehnt. Die Uhr wird
nur über den Cloud-Zugang gestellt; eine Anlage ohne Cloud-Konto lehnt die
Aktion ab (siehe [lokaler Zugang für iCom](icom-local-access.de.md#schreiben)).

### Variabler Stromtarif

Die Integration fragt ein iCom-Gateway bei der Erkennung, ob seine
Tarifoptimierung (SmartGrid, TBSO) eingeschaltet ist
(`/application/tbso/enable`), und nach der Nummer seines Tarifs
(`/application/tbso/electricity/tariffID`). Antwortet es, erscheinen die
Diagnose-Entitäten **Tarifoptimierung aktiv** und **Tarifnummer
(Tarifoptimierung)**, beide standardmäßig aktiviert (eine Installation, bei
der die Integration sie deaktiviert hatte, bekommt sie einmalig aktiviert,
außer „Neu hinzugefügte Entitäten aktivieren“ ist ausgeschaltet; ihre
Entity-IDs bleiben). Die Tarifnummer ist eine ganze Zahl, keine Kennung; ein
Wert mit Nachkommastellen erscheint ohne sie (3,5 als 3). Beide
werden stündlich gelesen, sodass
eine Änderung in der App ohne Neustart sichtbar wird; eine Lesung, die drei
Stunden lang nicht erneuert wurde, wird nicht angezeigt. Der Zustand wird
unabhängig von Groß- und Kleinschreibung erkannt (etwa `On` oder `OFF`). Die
Nummer 0 ist die Werkseinstellung, die Nummer 5 steht für einen abgemeldeten
Tarif; beide und eine Nummer außerhalb der gemeldeten Grenzen bedeuten „kein
Tarif gewählt“ (Attribut `tariff_selected: false`). Eine Ablehnung, ein
fehlender Pfad oder ein Serverfehler gilt als „nicht vorhanden“ und
beeinflusst die übrige Erkennung nicht. Die Tarifnummer wird nie geschrieben:
Die Wahl eines Tarifs bleibt in der App EasyRemote bzw. IVT Anywhere.

**SmartGrid ein- und ausschalten (iCom).** Meldet das Gateway
`/application/tbso/enable` als schreibbar mit einem Wert `on` und `off`,
erscheint der Schalter **SmartGrid-Tarifoptimierung** (*Konfiguration*,
standardmäßig deaktiviert). Ausschalten geht immer. Einschalten geht wie in
den älteren Apps nur mit gewähltem Tarif und solange jeder Heizkreis, den das
Gateway meldet, genau `manual` zeigt; sonst sagt der Schalter, warum, und
sendet nichts. Tarif und alle Heizkreise werden in derselben Anfrage wie der
Schalter neu gelesen. Der Schalter ändert nie einen Heizkreis und schreibt
nie die Tarifnummer. Jede Änderung wird einmal gesendet und zurückgelesen.
Erwartet, an einer echten Anlage ungetestet.

**Änderungen bei eingeschaltetem SmartGrid (iCom).** Eine neue Betriebsart
eines Heizkreises (auch aus der Klimaentität oder **Anlage bedienen**)
schaltet SmartGrid zuerst aus, wie die Apps: Der Schalter wird mit seinem
Wert `off` geschrieben und zurückgelesen, erst dann wird die Betriebsart
einmal geschrieben. Ein Hinweis in Home Assistant sagt, dass SmartGrid jetzt
aus ist; schalte es wieder ein, wenn du es weiter nutzen möchtest. Lässt sich
SmartGrid nicht ausschalten (das Gateway meldet es nicht als schreibbar,
lehnt ab oder bestätigt es nicht), bleibt die Betriebsart unverändert. Der
Raumsollwert (auch der vorübergehende Sollwert, dessen Zurücksetzen und das
Ausschalten mit 0) wird nur abgelehnt, solange die aktuelle Stunde einen
bekannten Tarifstatus hat, also solange die optimierten Stunden des
aktuellen Tages gelesen sind und die aktuelle Stunde darin einen Wert hat;
die Meldung bittet darum, SmartGrid in der App oder mit dem Schalter oben
auszuschalten. Der Zustand wird unmittelbar vor jeder Änderung neu gelesen,
in derselben Anfrage wie die übrigen Prüfungen der Änderung; ohne den Pfad
oder mit einem Wert, der weder an noch aus ist, wird nichts gesperrt.
Temperaturniveaus, die Sommer-/Winter-Umschaltung, die Kühlseite eines
Kreises und Warmwasser bleiben frei. Die Klimaentität bietet in dieser Zeit
keine Zieltemperatur an und zeigt das Attribut `write_lock: tbso`. An einer
echten Anlage mit eingeschaltetem TBSO noch nicht bestätigt.

**Optimierte Stunden (iCom-Wärmepumpe).** Auf einer
iCom-Wärmepumpe mit eingeschalteter Tarifoptimierung und gewähltem Tarif fragt
die Integration einmal am Tag, nur lesend und über den Cloud-Zugang, beim
Tarifdienst des Herstellers, welche Stunden des Tages optimiert sind. Zuerst
nimmt sie den Weg der App HomeCom Easy
(`tariff/gateways/{gateway}/hcRetroBridge/gservice_tariff/relativePrice/{tarif}?recording-type=average`);
antwortet dieser Weg nicht, fragt sie über die Ressourcen des Gateways
(`/gservice_tariff/relativePrice/{tarif}?interval={tag}`). Der Weg, der
geantwortet hat, wird danach zuerst gefragt. Das ist eine Anfrage am Tag,
zwei, solange der erste Weg nicht antwortet. Der Diagnose-Binärsensor
**SmartGrid: optimierte Stunde** (standardmäßig deaktiviert) ist während einer
optimierten Stunde an, gezählt in der Stunde der Gateway-Uhr, und nennt die
optimierten Stunden des Tages im Attribut `optimised_hours`. Steht die
Gateway-Uhr schon im nächsten Tag (kurz vor Mitternacht, wenn sie vorgeht),
hat der Sensor keinen Wert. An den Tagen, an denen die Sommerzeit beginnt
oder endet, zählt eine Antwort mit 23 oder 25 Stunden in Stunden seit
Mitternacht; bei einer Antwort anderer Länge hat eine Stunde, die sich nicht
eindeutig zuordnen lässt, keinen Wert. Nach einer
fehlgeschlagenen Anfrage fragt er eine Stunde später erneut; ein Weg, der
abgelehnt hat, wird erst am nächsten Tag wieder gefragt. Ohne Antwort für den
aktuellen Tag hat der Sensor keinen Wert. Schlägt das Lesen der Tarifwerte
selbst fehl, bleiben die Stunden, solange diese Werte angezeigt werden
(3 Stunden); nur das Ausschalten der Optimierung oder ein anderer Tarif
beendet sie sofort. Die Diagnose zeigt den Weg, der geantwortet hat, und je
Weg die Ergebnisklasse und den HTTP-Status der letzten Anfrage, nie Preise
oder Tarifnamen. Erwartet, an einer echten Anlage ungetestet; ob der
Cloud-Zugang diese Pfade beantwortet, ist noch nicht bekannt.

**Preis der aktuellen Stunde (iCom-Wärmepumpe).** Der Diagnose-Sensor
**SmartGrid: Preis der aktuellen Stunde** (standardmäßig deaktiviert) zeigt
den Preis des Tarifs für die aktuelle Stunde, mit den Preisen des Tages im
Attribut `hourly_prices` (nicht aufgezeichnet). Die Preise werden nur
gelesen, solange dieser Sensor aktiviert ist: einmal am Tag über den Weg, der
die optimierten Stunden beantwortet hat (`recording-type=actual`), mit
denselben Regeln für neue Versuche; das ist eine Anfrage mehr am Tag. Ohne
Antwort für heute hat der Sensor keinen Wert. Ein fehlgeschlagenes Lesen der
Preise ändert sonst nichts. Erwartet, an einer echten Anlage ungetestet.

**K30/K40.** Die Tarifwerte einer K30/K40 (`/system/variableTariff/*`) sind
deaktivierte Diagnose-Sensoren. Die Einstellungen, die das Gateway als
schreibbar meldet, lassen sich auch ändern, wie in der
App HomeCom Easy. Alle diese Bedienelemente stehen in der Kategorie
*Konfiguration* und sind **erwartet, an einer echten Anlage ungetestet**.
Die beiden Schalter der Tarifoptimierung sind
standardmäßig aktiviert; die Sollwerte, die Schalter für hohen und niedrigen
Preis und der Tarif bleiben deaktiviert:

- **Variabler Tarif: Sollwert mittlerer Preis**, **Sollwert niedriger Preis**
  und **Sollwert hoher Preis** (Zahlen in °C). Das Gateway speichert Niedrig- und
  Hochpreis-Sollwert als Abstand zum Mittelpreis-Sollwert (Niedrig = Mitte +
  `ch/lowPriceDelta`, Hoch = Mitte − `ch/highPriceDelta`); die Zahlen zeigen
  und nehmen die absoluten Temperaturen. Mit °F in Home Assistant zeigen sie
  den Schritt umgerechnet (0,5 °C sind 0,9 °F), und ein in °F gesetzter Wert
  geht auf den nächsten Schritt in °C. Ein neuer Niedrig- oder
  Hochpreis-Sollwert schreibt seinen Abstand; ein neuer Mittelpreis-Sollwert
  schreibt den Mittelpreis-Sollwert und danach beide Abstände, sodass Niedrig-
  und Hochpreis-Sollwert bleiben, wo sie waren. Die drei Werte werden
  unmittelbar vor und nach der Änderung gelesen, und die absoluten Sollwerte
  werden aus dem gerechnet, was das Gateway meldet. Passen sie nicht zur
  Eingabe, werden die vorherigen Werte zurückgeschrieben, und die Änderung
  endet mit dem Fehler, dass die Umrechnung nicht passt. Nach einer Anfrage
  ohne rechtzeitige Antwort wird der Rest nicht gesendet. Ein Wert, der die
  gemeldeten Grenzen eines der drei Pfade verlassen würde, wird abgelehnt,
  bevor etwas gesendet wird. Die drei Zahlen gibt es nur, solange alle drei
  Pfade mit beiden Grenzen schreibbar sind.
- **Tarifoptimierung Heizen** und **Tarifoptimierung Warmwasser**
  (`on`/`off`), **Warmwasser bei hohem Preis** und **Warmwasser bei
  niedrigem Preis** (`yes`/`no`): Schalter, nur wenn das Gateway genau diese
  zwei Werte meldet. Auch die Lesewerte für Heizen und Warmwasser sagen, welcher
  sie sind (*Tarifoptimierung Heizen (Status)*, *Tarifstatus Warmwasser*). Die
  Lesewerte für Warmwasser bekommen die Entitäts-IDs
  ihrer eigenen Namen (`…_anlage_tarifoptimierung_warmwasser`,
  `…_anlage_tarifstatus_warmwasser`). In einer vor 0.9.3 eingerichteten
  Installation hießen sie wie die Lesewerte für Heizen und bekamen daher eine
  Entitäts-ID mit `_2` (`sensor.<gerät>_anlage_tarifoptimierung_2`,
  `sensor.<gerät>_anlage_status_2`); nach dem Update ändert die Integration
  eine solche `_2`-Entitäts-ID einmal beim nächsten Start, wenn Home Assistant
  sie vergeben hat und die neue Entitäts-ID frei ist; Einstellungen und
  Verlauf bleiben bei der Entität. Eine selbst gesetzte Entitäts-ID bleibt.
  Automationen mit der `_2`-Entitäts-ID brauchen die neue.
- **Variabler Tarif: Tarif**: eine Auswahl nur über eine Liste von Tarifen,
  die das Gateway meldet; ohne Liste bleibt es eine Lesung.
- **Variablen Tarif abmelden** (eine Taste, standardmäßig deaktiviert): nur
  wenn das Gateway den Tarif (`/system/variableTariff/tariffId`) als
  schreibbaren Text meldet und ein Tarif gesetzt ist. Ein Druck schreibt
  einmal den leeren Text, wie die App, und liest den Tarif zurück, bis er
  leer ist. Die Integration schreibt nie eine Tarifnummer; den Tarif wieder
  einrichten geht in der App HomeCom Easy.

Preise und Unterstützungsstatus einer K30/K40 sind Lesewerte:

- **Preisliste** (`/system/variableTariff/priceInfo`): ein Sensor je Teil
  des Eintrags, der gerade gilt (Preis, **Preisstufe** niedrig/neutral/hoch,
  **Preisstatus**, Beginn und Ende); ohne einen solchen Eintrag kein Wert.
  Der Preis ist standardmäßig aktiviert und nennt die Preise des Tages im
  Attribut `prices_today` (nicht aufgezeichnet); die übrigen Teile bleiben
  deaktiviert. Neben der regulären Lesung wird die Liste des aktuellen Tages
  einmal am Tag mit `?interval={tag}` gelesen wie in der App, nur wenn das
  Gateway den Pfad gemeldet hat; nach einem Fehler einmal je Stunde erneut,
  nach einer Ablehnung am nächsten Tag. Eine Zeit ohne Versatz zählt in der
  Zeitzone von Home Assistant.
- **Aktuelle Preisstufe**: Die Zahl von
  `/system/variableTariff/currentPriceCatagorization` behält ihren Sensor;
  ein zweiter Sensor zeigt sie als niedrig (-1), hoch (1) oder neutral (jede
  andere Zahl).
- **Unterstützungsstatus**: `vta_gateway`, wenn das Gateway es nennt, sonst
  `blocked`, sonst `in_evaluation`, sonst `not_supported`. Das Attribut
  `offered` sagt, ob der variable Tarif angeboten wird (`vta_gateway` oder
  `blocked`), `entries` nennt die bekannten Einträge.

### Lüftung (Betriebsart und Filterlaufzeit)

Meldet das Gateway eine Lüftungseinheit (`/ventilation/{zone}`), bietet die
Integration an:

- Ein Auswahlfeld **Lüftungsbetriebsart** auf `/ventilation/{zone}/operationMode`
  mit den bekannten Betriebsarten: `time`
  (Zeitprogramm), `off`, `min`, `red`, `nom`, `max` (Lüfterstufen 1 bis 4),
  `dem` (Bedarf), `party`, `powerVent` (Intensivlüftung), `fireplace`,
  `fallAsleep` (Einschlafen) und `freefct` (freie Funktion). Angeboten werden
  nur Betriebsarten, die die Einheit selbst auflistet; `exhaustOnly` (nur
  Abluft) wird nie angeboten. Die
  Lüfterstufe wird über diese Betriebsart geändert, nicht über
  `exhaustFanLevel`, das ein reiner Sensor bleibt. **Dieses Auswahlfeld ist
  standardmäßig aktiviert**. Bitte beachten: `off` schaltet die Lüftung der
  ganzen Einheit aus, `fireplace` ändert die Luftführung für die
  Kaminfunktion; wählen Sie sie bewusst. Bei einer Vent 5000 C erschien das
  Auswahlfeld (aktiviert) und zeigte dieselbe Betriebsart wie der
  Lüftungssensor (von einem Nutzer in Diskussion #111 bestätigt); das
  Umschalten der Betriebsart wurde noch nicht
  gemeldet.
- Eine Zahl **Maximale Filterlaufzeit** auf `/ventilation/{zone}/filter/maxRunTime`
  (in Monaten), standardmäßig deaktiviert und nur mit den Grenzen, die die
  Einheit meldet. Der Filter wird von der Integration nicht zurückgesetzt:
  Dafür gibt es einen eigenen Befehl, der hier weder gelesen noch
  geschrieben wird.
- Ein Schalter **Sommer-Bypass-Freigabe** auf
  `/ventilation/{zone}/summerBypass/enable` (die Werte `yes` und `no` der
  Einheit) und eine Zahl **Dauer Sommer-Bypass** auf
  `/ventilation/{zone}/summerBypass/duration` (in der Einheit, die das Gerät
  meldet, bei den bekannten Geräten Stunden, in ganzen Schritten innerhalb
  der gemeldeten Grenzen, zum Beispiel 1 bis 12), beide standardmäßig
  deaktiviert und nur, wenn die Einheit genau `yes` und `no` auflistet bzw.
  beide Grenzen meldet und das Schreiben erlaubt. Der Schalter ist die
  manuelle Freigabe des Bypasses, nicht die Stellung seiner Klappe: Die
  Klappe kann offen stehen, während die Freigabe `no` zeigt. Die
  Klappenstellung ist ein Messwert des lokalen Zugangs
  (`summerBypass/flapPower`). Beide Werte bleiben zusätzlich als deaktivierte
  Sensoren. Erwartet, an keiner echten Anlage getestet.
- Eine Zahl für den Luftvolumenstrom jeder Stufe, die die Einheit als
  beschreibbar mit beiden Grenzen meldet
  (`/ventilation/{zone}/ventilationLevels/{stufe}`, zum Beispiel `max`, `min`
  und `red`), benannt nach ihrer Stufe wie die Stufen-Sensoren, innerhalb
  dieser Grenzen und in der gemeldeten Schrittweite (ohne eine in ganzen
  Schritten), in der gemeldeten Einheit (meist %, bei manchen Geräten m³/h).
  Stufen, die die Einheit nur lesbar meldet, bleiben Sensoren. Auswahlfelder
  **Bedarf nach Luftqualität** und **Bedarf nach Luftfeuchtigkeit** auf
  `/ventilation/{zone}/demand/indoorAirQuality` und `demand/relativeHumidity`
  über die Werte, die die Einheit auflistet (mindestens zwei, der aktuelle
  darunter), so gezeigt, wie die Einheit sie benennt. Alle sind standardmäßig
  deaktiviert und erscheinen bei den Konfigurationsentitäten. Erwartet, an
  keiner echten Anlage getestet.

Jede Änderung liest die Einstellung zuerst vom Gateway, sendet genau eine
Anfrage und liest sie zurück; eine Änderung wird nicht erneut gesendet. Es
entsteht nichts, wenn das Gateway den Pfad nicht meldet, das Schreiben nicht
erlaubt oder keine passenden Betriebsarten oder Grenzen meldet. Die
Lüftungswerte `demand/*`, `sensors/exhaustTemp`,
`extractTemp`, `outdoorTemp`, `internalAirQuality` und `internalHumidity`
gibt es als deaktivierte Diagnose-Sensoren. Erwartet, an einer echten Anlage
ungetestet.

Eine Lüftungseinheit an einem iCom-Gateway oder an einer Anlage mit
ModBus-Bus (`/system/bus` = `MODBUS`) ist nur lesbar: Messwerte und
Programm werden angezeigt, aber es gibt keine Betriebsartauswahl, keine
Filterlaufzeit, keine Sommer-Bypass-Steuerung, keine Einstellung der
Stufen-Luftmengen oder des Bedarfs und keine Bearbeitung des
Lüftungsprogramms; ein Aktionsaufruf
auf eine solche Einstellung wird abgewiesen, bevor etwas gesendet wird (die
Diagnose nennt den Grund `icom_ventilation_read_only`). Für die Lüftung an
K30/K40-Gateways gilt das nicht.

### iCom-Anlagen an einem EMS1- oder CAN-Bus

Ältere Kessel und Wärmepumpen hinter einem iCom-Gateway melden den Bus
`EMS1_0` oder `CAN` (`/system/bus`) und haben eigene Pfade und Codes. Dort
bietet die Integration statt der üblichen diese Steuerungen an, standardmäßig
aktiviert und jeweils nur, wenn das Gateway den Pfad als
beschreibbar mit passenden Werten oder Grenzen meldet (erwartet, an keiner
echten Anlage getestet):

- **Heizkreis-Betriebsart** (`operationMode`): EMS1 `night`, `day`, `auto`
  und die Dauerbetriebsarten (`permanentlyFrost`, `permanentlyLow`,
  `permanentlyHigh`); CAN `exception`, `normal`, `automatic`. Ein Messwert
  `heating_off` wird angezeigt, aber nie angeboten. Die Klima-Entität zeigt
  diese Betriebsarten nur an.
- **Temperaturstufen** eines Heizkreises (`temperatureLevels/day` und
  `night` bei EMS1, `normal` und `exception` bei CAN) mit Grenzen und
  Schritt des Gateways. Eine Änderung ändert die gespeicherte Stufe dauerhaft,
  sie ist keine vorübergehende Übersteuerung. Jede Stufe behält ihre eigenen
  Grenzen vom Gateway; Tag und Nacht begrenzen sich nicht gegenseitig. Bei
  EMS1 sind auch die Stufen der Dauerbetriebsarten (`frost`, `low`,
  `high`) Zahlen (*Frostschutztemperatur*, *Absenktemperatur*,
  *Komforttemperatur*). Sie sind standardmäßig deaktiviert bei einem Kreis,
  der auch `day` oder `night` meldet, und aktiviert bei einem Kreis, der
  keine der beiden meldet (zum Beispiel mit einem Regler FW100, der nur
  `high`, `low` und `frost` und die Betriebsarten `auto`,
  `permanentlyFrost`, `permanentlyLow` und `permanentlyHigh` hat). Jeder
  Kreis entscheidet nach seinen eigenen Stufen. Das gilt beim Anlegen der
  Entität; eine schon vorhandene Entität behält ihren Zustand. Die Messwerte
  der Stufen tragen dieselben Namen (*Komforttemperatur*, *Tagtemperatur* …).
  Bei manchen Reglern darf die Frostschutztemperatur nicht über der
  Absenktemperatur liegen; das Gateway meldet keine solche Grenze und behält
  dann ohne Fehler den alten Wert. Eine Frostschutztemperatur über der
  Absenktemperatur, die nicht bestätigt wird, bekommt deshalb eine Meldung
  mit diesem Hinweis.
- Nur EMS1: die **Warmwasserstufen** (`temperatureLevels/on` und, wenn das
  Gateway sie meldet, `off`) mit Grenzen und Schritt des Gateways,
  standardmäßig aktiviert wie Tag und Nacht.
- **Warmwasser-Betriebsart**: EMS1 `off`, `on`, `auto`; CAN `Always_Off`,
  `Always_On`, `Automatic`. Der Warmwasserbereiter zeigt sie als Aus, Ein
  und Automatik.
- Nur CAN: die **Warmwasserstufen** (`dhwSpLevels/…`), die **aktive
  Warmwasserstufe** (`activatedTemperatureLevel`: Supersparen, Eco oder
  Komfort, soweit gemeldet) und **Extra-Warmwasser (Stunden)**
  (`extraDhw/time`, in ganzen Stunden, 0 beendet es).

Jede Änderung liest die Einstellung frisch, sendet genau eine Anfrage und liest
sie nach dem iCom-Plan zurück; nichts wird wiederholt. Für EMS2-Anlagen und
andere Gateways gilt das nicht.

Eine CAN-Anlage zeigt außerdem diese Werte (erwartet, an keiner echten Anlage
getestet); an jedem anderen Bus wird keiner davon gelesen:

- die **Außentemperatur** (`/system/sensors/outdoorTemperatures/t1`, auch
  ohne Einheit in °C) und den **Verdichter** (`/systemStates/compressor`, wie
  gemeldet), beide aktiv;
- den **Sammelalarm** (`/systemStates/summaryAlarm`): nur der exakte Wert
  `ON` ist eine aktive Störung, eine ohne Code, in den üblichen
  Störungs-Entitäten (siehe [Störungen](faults.de.md)); sie endet nach zwei
  Lesungen ohne Alarm;
- **Extra-Warmwasser aktiv** (`extraDhw/activationStatus`, `ON`/`OFF` in
  beliebiger Schreibweise, aktiv) und, deaktiviert, dessen
  **Stopptemperatur** und **Dauer**;
- das **aktive Warmwasserprogramm** (`activeDhwTimeProgram`) und dieses
  Programm selbst (`dhwTimePrograms/<Name>`, ein Abschnitt je Tag, siehe
  unten);
- die **Anlagenart** (`/system/appliance/type`, deaktiviert); sie ist die
  Anlagenart einer solchen Anlage, die Wärmeerzeugerarten der EMS-Pfade
  zählen dafür nicht.

Das Warmwasserprogramm einer CAN-Anlage hat je Tag zwei Punkte, einen Beginn
und ein Ende. Dazwischen gilt die Stufe des Beginns, vor dem Beginn und ab
dem Ende die Stufe des Endpunkts; haben beide dieselbe Uhrzeit, läuft der
ganze Tag mit der Stufe des Endpunkts. Sensor und Zeitprogramm-Dialog zeigen
jeden Tag so ab Mitternacht. Das Programm lässt sich im Zeitprogramm-Dialog
ändern: Ein Tag behält einen Abschnitt (er beginnt um 00:00 auf einer Stufe
und kann einmal auf eine andere Stufe und zurück wechseln), angeboten werden
nur die Stufen, die das Programm schon enthält, ein geänderter Tag geht als
seine zwei Punkte hinaus und ein unveränderter genau wie gelesen. Die Auswahl
**Aktives Warmwasserprogramm** (standardmäßig aktiviert) wechselt zwischen
den Programmen, die das Gateway erlaubt (mindestens zwei, das aktuelle
darunter), mit einem Schreibvorgang und Rücklesen. Etwa fünf Sekunden nach
einem bestätigten Wechsel wird das neu aktive Programm einmal gelesen,
zusammen mit dem Namen noch einmal, und mit einem eigenen Sensor gezeigt; die
Programm-Sensoren und der Zeitprogramm-Dialog haben dann seine Schaltpunkte.
Ein nicht bestätigter Wechsel liest kein Programm. Scheitert dieses Lesen,
ist das kein Ausfall (keine Entität wird unverfügbar), und es wird nicht
sofort wiederholt: Das Programm wird mit dem regulären Lesen der Programme
erneut gelesen (nach einer Zugriffsverweigerung, HTTP 403, erst nach deren
üblicher Pause), und die nächste Suche der Anlage liest es ebenfalls. Jeder
Programm-Sensor trägt sein Programm im Namen, zum Beispiel
**Warmwasser-Zeitprogramm A (CAN-Bus)** hinter dem Namen des
Warmwasserkreises, und das Attribut `active`: `true` für das Programm, das
das Gateway als aktiv nennt, `false` für die anderen. Nach einem bestätigten
Wechsel wechselt es sofort; ohne aktuellen Namen des aktiven Programms fehlt
das Attribut. Die Entitäts-IDs bestehender Sensoren bleiben, wie sie sind.
Erwartet, an keiner echten Anlage getestet.

Der **Urlaub eines Heizkreises** einer CAN-Anlage (`holidayMode/startStop`
und `holidayMode/activated`) erscheint im Urlaubszustand des Heizkreises:
ein, solange der Urlaub eingeschaltet ist (`ON`) und die Zeit des Gateways
im Zeitraum liegt (die Zeit von Home Assistant plus die letzte Abweichung
der Gateway-Uhr, `/gateway/DateTime`; ohne gültige Abweichung die Zeit von
Home Assistant). Der Urlaub endet mit dem Beginn (0:00 Uhr) des Enddatums
des Zeitraums; die Aktion nennt dieses Feld deshalb **Rückkehrtag**. Ein
Zeitraum von nur einem Tag (erster Tag und Rückkehrtag gleich) ist diesen
ganzen Tag ein. Der Sensor **Urlaubsmodus aktiv** des Gateways zählt diese
Urlaube mit: Er ist ein, solange der Urlaub eines Heizkreises ein ist, auch
ohne Urlaubsplätze. Die Aktion `bosch_buderus_heating.set_can_bus_holiday`
(Gateway-Gerät, Heizkreis wie `hc1`, erster Tag und Rückkehrtag) setzt ihn in
zwei Schritten nacheinander: zuerst den Zeitraum, zurückgelesen, und erst wenn
er bestätigt ist den Schalter `ON`, zurückgelesen. Scheitert der erste
Schritt, wird nichts weiter gesendet. Scheitert der zweite, bleibt der
Zeitraum wie geschrieben, und die Aktion meldet, dass der Urlaub nicht
eingeschaltet ist. Mit `active: false` schaltet die Aktion den Urlaub nur aus.
Ein Wert, den das Gateway schon hat, wird nicht erneut gesendet. Sie wird
abgelehnt, solange das Gateway nicht den Bus CAN und beide Werte als
beschreibbar meldet (erwartet, an keiner echten Anlage getestet). Der Urlaub
wird nur über den Cloud-Zugang gesetzt; eine Anlage ohne Cloud-Konto lehnt die
Aktion ab (siehe [lokaler Zugang für iCom](icom-local-access.de.md#schreiben)).
Bei mehreren Gateway-Geräten prüft die Aktion zuerst jedes
Gerät (Bus, beide Werte beschreibbar, Daten); kann eines den Urlaub nicht
übernehmen, endet die Aktion, bevor ein Gerät geändert wird.

### Hybridanlagen: Strategie und Energiepreise

Meldet eine Hybridanlage (Wärmepumpe mit Gas- oder Ölkessel) die
Regelungsstrategie und die Energiepreise als schreibbar, erscheinen die
Bedienelemente unten. Das Schreiben des Strompreises ist auf einer Hybridanlage
mit Logamax plus GB172i.2, Wärmepumpe WLW MB 5 AR und Hybridmodul HYC25 an
einem MX300 bestätigt (gemeldet von markoox in #138): Rücklesen und
Hersteller-App zeigen den geschriebenen Preis, und die Strategie
*Kostenoptimiert* wird richtig gelesen. Die Einspeisevergütung wurde nicht
getestet; die übrigen Bedienelemente (Strategie-Auswahl, Gaspreis oder
Ölpreis) sind **erwartet, an einer echten Anlage ungetestet**. Die Strategie
ist standardmäßig aktiviert; die Energiepreise
bleiben **standardmäßig deaktiviert**, aktiviere sie bei Bedarf in den
Entitäts-Einstellungen. Sie stehen in der Kategorie *Konfiguration* und im
Reiter **Hybrid** von **Anlage bedienen**.

- **Hybrid-Regelungsstrategie** (Auswahl am Gerät des Wärmeerzeugers):
  bietet die Strategien an, die die Anlage meldet und die die Integration
  kennt. Die Strategien sind *Kostenoptimiert* (die
  Anlage wählt nach Energiepreisen und Wirkungsgrad), *Wärmepumpe
  optimiert*, *Wärmepumpe bevorzugt* (der Kessel hilft nur, wenn die
  Wärmepumpe nicht reicht, und beim Abtauen; der Komfort kann leiden), *Am
  klimafreundlichsten* (der Komfort kann leiden), *Nur Kessel* (die
  Wärmepumpe bleibt aus) und *Bivalent alternativ* (Umschaltung am
  Bivalenzpunkt; gemeldet als `bivalentAlternativeMode` oder
  `bivalent_alternative`, beides eine Option). Meldet die Anlage keine Liste
  der Strategien (oder eine leere), bietet die Auswahl *Kostenoptimiert* und
  *Wärmepumpe optimiert* an, wie die App EasyControl; eine
  aktuelle Strategie, die keine der beiden ist, wird als unbekannt angezeigt.
  Mit gemeldeter Liste und weniger als zwei nutzbaren Strategien gibt es
  keine Auswahl.
- **Strompreis**, **Gaspreis**, **Ölpreis** und **Einspeisevergütung**
  (Zahlen am Gerät der Anlage): nur sichtbar, wenn die Anlage den Preis als
  schreibbar meldet; eine Grenze, die sie nicht meldet, gilt wie bei den Apps
  als 0 bzw. 1000. An einem K30/K40-Gateway lässt sich
  jeder gemeldete Energiepreis setzen, Gas und Öl auch
  gleichzeitig, wie in der App HomeCom Easy; an einem Raumregler richtet sich
  der Brennstoffpreis nach der Art des Wärmeerzeugers wie in der App
  EasyControl (Ölpreis bei einer Öl-Hybridanlage, Gaspreis bei einer
  Gas-Hybridanlage, beide, wenn die Art es nicht sagt). Grenzen, Schrittweite
  (ein Hundertstel ohne Angabe) und Einheit sind die der Anlage; die Zahl
  zeigt diese Einheit und rechnet nichts um. Ein Wert außerhalb der Grenzen
  oder neben der Schrittweite wird abgelehnt, nicht gerundet: Die Anlage würde
  ihn gerundet speichern, und die Änderung ließe sich nie bestätigen. Manche
  Anlagen bieten keine Preise an, solange die Strategie nicht *Kostenoptimiert*
  ist (beobachtet an einem MX300 mit *Wärmepumpe optimiert*); die Preis-Zahlen
  sind dann nicht verfügbar, nach einem Neustart nicht bereitgestellt, und
  kommen nach dem Wechsel auf *Kostenoptimiert* zurück. Der
  Reparaturhinweis fehlender Bedienelemente nennt sie in dieser Zeit nicht.
- **Bivalenzpunkt** (Zahl in °C, standardmäßig deaktiviert): nur wenn die
  Anlage `/heatSources/hybrid/bivalentSetpoint` als schreibbar mit beiden
  Grenzen meldet; die Schrittweite ist die gemeldete, sonst 0,5 °C.
- **Erinnerung Energiepreise** (Schalter) und **Datum Erinnerung
  Energiepreise** (Datum), beide standardmäßig deaktiviert, nur wenn die
  Anlage `reminderEnable` (genau `on`/`off`) und `reminderDate` als
  schreibbar meldet. Wie bei den Apps ist das Datum frühestens morgen, und die
  Erinnerung lässt sich nur mit einem solchen Datum einschalten: zuerst das
  Datum setzen, dann die Erinnerung einschalten. Ausschalten geht immer. Nach
  jeder der beiden Änderungen werden beide neu gelesen.

Jede Änderung wird unmittelbar vor dem Senden auf der Anlage neu gelesen,
einmal gesendet und durch erneutes Lesen bestätigt; sie wird nie
wiederholt. Ein Wert, den die Anlage schon hat, wird nicht erneut gesendet.
Lehnt die Anlage eine Strategie ab, weil eine Voraussetzung fehlt (HTTP 412),
sagt die Meldung das: Bei der Hybrid-Regelungsstrategie fehlen dann meist
Energiepreise, die zuerst eingetragen werden, in der App oder mit den
Preis-Zahlen oben. Hinweise für Automationen:

- Nimm die Einheit, die die App zeigt. Zeigt die App Euro je Kilowattstunde,
  sind 30 Cent `0.30`, nicht `30`.
- Preise unter der unteren Grenze (etwa negative Spotpreise) werden
  abgelehnt; begrenze sie vorher in der Automation, wie im Beispiel unten.
- Ein Börsenpreis ohne Abgaben und Gebühren führt zu einer falschen
  Kostenentscheidung; nimm den Preis, den du tatsächlich zahlst.
- Ändere einen Preis nur, wenn er sich ändert. Wie oft die Anlage Preise
  annimmt und wie schnell die kostenoptimierte Strategie darauf reagiert,
  wurde nicht geprüft.
- Preise aus Home Assistant setzen die Erinnerung in der App nicht zurück.
  Der Sensor
  **Energiepreis-Erinnerung: Datum** zeigt das Datum nur, solange die
  Erinnerung eingeschaltet und ein Datum gesetzt ist; der Platzhalter
  `0000-00-00` erscheint als unbekannt.

```yaml
automation:
  - alias: Hybrid electricity price
    triggers:
      - trigger: state
        entity_id: sensor.my_hourly_price
    actions:
      - action: number.set_value
        target:
          entity_id: number.plant_electricity_price
        data:
          value: "{{ [states('sensor.my_hourly_price') | float(0.3), 0] | max | round(2) }}"
```

Die Sensoren **Hybrid-Regelungsstrategie**, die Preissensoren und der
Bivalenzpunkt bleiben erhalten; der Strategie-Sensor zeigt den übersetzten
Namen der Strategie, und der PV-Preis heißt **Einspeisevergütung**.

**Gateway-Update nötig (XCU-Hybridmanager).** Ist an einer
K30/K40 die erste Hybridkomponente (Platz 83 in `/system/info`) ein
XCU-Hybridmanager und die Gateway-Firmware älter als 14.00.00, bittet ein
Reparaturhinweis um ein Gateway-Update. Bis dahin werden Strategie- und
Preis-Bedienelemente nicht angeboten, und vorhandene lehnen Änderungen ab,
wie in der App HomeCom Easy; die Messwerte bleiben. Bei unbekannter Firmware
wird nichts gesperrt, und die Diagnose zeigt `gateway_update_required: null`.

### Hybridanlagen am Raumregler: Leisemodus

Die Integration fragt einen Raumregler (EasyControl, MyMode) einer
Hybridanlage nach seinem Leisemodus (`/heatSources/hybrid/lowNoise/shortcut`),
aber nur, wenn die Art des Wärmeerzeugers eine Hybridanlage ist (`Hybrid`,
`Hybrid_Gas` oder `Hybrid_Oil`). Antwortet er, zeigt der Sensor
**Hybrid-Leisemodus** den Modus (*Aus*, *Geräuschreduzierung* oder
*Wärmepumpe aus*) mit der Dauer in Stunden im Attribut `duration`; er ist
standardmäßig aktiviert. Meldet der Regler die Struktur als schreibbar,
entstehen zwei Bedienelemente in der Kategorie *Konfiguration* (standardmäßig
aktiviert), wie in der App EasyControl:

- **Hybrid-Leisemodus: Modus** (Auswahl): *Geräuschreduzierung* oder
  *Wärmepumpe aus* startet den Modus für die Dauer unten; *Aus* beendet ihn
  und sendet dabei die gerade gelesene Dauer. *Wärmepumpe aus* überlässt das
  Heizen für diese Zeit dem Kessel. Der Regler beendet den Modus nach Ablauf
  der Dauer selbst.
- **Hybrid-Leisemodus: Dauer** (Zahl, 1 bis 24 Stunden): die Dauer des
  nächsten Starts. Sie sendet selbst nichts und behält ihren Wert über einen
  Neustart; solange sie nicht gesetzt ist, gilt die vom Regler gelesene Dauer
  (eine Stunde, wenn diese außerhalb von 1 bis 24 liegt).

Jede Änderung liest die Struktur zuerst, sendet sie einmal als Ganzes
(`[{"duration": 8, "mode": "active_low"}]`) und liest sie zurück; sie wird nie
wiederholt. Eine Struktur anderer Form (kein Listenelement, eine Dauer, die
keine ganze Zahl ist) erscheint als unbekannt und bietet keine Bedienung an.
Erwartet, an einer echten Anlage ungetestet.

<!-- site:schedules-de -->

### Brennstofftank und Energie-Monitoring

Meldet ein Gerät seine Tankwerte unter `/heatSources/energyMonitoring` oder
unter einem Wärmeerzeuger (`/heatSources/hsN`) als schreibbar mit beiden
Grenzen, sind sie auch Zahlen: **Tankstand**, **Minimaler Tankstand**,
**Maximaler Tankstand** und **Verbrauch Energie-Monitoring** (kWh,
Schrittweite wie gemeldet, sonst 0,1) und **Korrekturfaktor** (ohne Einheit,
Schrittweite wie gemeldet, sonst 0,01). So lässt sich etwa der Tankstand nach
dem Tanken setzen. Sie stehen in der Kategorie *Konfiguration* und sind
standardmäßig deaktiviert. Jede Änderung wird unmittelbar vor dem Senden neu
gelesen, einmal gesendet und durch erneutes Lesen bestätigt. Die Lesewerte
bleiben, wie sie sind. Erwartet, an einer echten Anlage ungetestet.

### Zeitprogramme Heizung und Warmwasser

**Konfigurieren > Zeitprogramme Heizung und Warmwasser** ändert die
Wochenprogramme A und B eines Heizkreises und das Programm A
des Warmwassers. Angeboten wird ein Programm nur, wenn das Gateway es als
schreibbar und in Gebrauch meldet, es in sauberer Form gelesen wird,
es ein Stufenprogramm (`level`) ist (aus einer aktuellen Lesung, wo der
Kreis seine Programmart meldet) und jede verwendete Stufe zu den gemeldeten
Temperaturstufen des Kreises gehört. Die Programmart schreibt nur ihr eigener,
bestätigter Schritt (siehe **Programmart** unten), die Programm- und
Kreisnamen nur ihre Text-Entitäten. Zeitprogramme werden nur über den
Cloud-Zugang geschrieben, auch an einem iCom-Gateway mit lokalem Zugang; eine
Anlage ohne Cloud-Konto schreibt sie nicht (siehe
[lokaler Zugang für iCom](icom-local-access.de.md#schreiben)).

Ein Heizprogramm bietet nur die Temperaturstufen an, die
sein Kreis listet, wie die App; ein Kreis ohne gelistete Stufen behält `eco`
und `comfort2`. Ein Programm mit einer Stufe, die der Kreis nicht listet,
lässt sich nur ansehen. Eine Programmart (`switchProgramMode`) mit
unbekanntem oder leerem Wert gilt wie in der App als Programm mit
Temperaturstufen; nur `absolute` macht es zu einem Programm mit
Temperaturen. Ein leeres Heizprogramm der Art `absolute` ist ein Programm
mit Temperaturen, und Punkte lassen sich hinzufügen. Ein
Warmwasserprogramm mit Temperaturen statt Stufen erscheint mit seinen
Temperaturen als nur Anzeige (`dhw_temperature_points`).

1. Programm wählen. Die Woche zeigt die Schaltpunkte jedes Tages und die
   gemeldeten Grenzen, zum Beispiel höchstens 2 Punkte pro Tag, 14 pro Woche
   und Uhrzeiten im 15-Minuten-Raster. Ein Heizprogramm, das nicht aktiv ist,
   und das Warmwasserprogramm, das nur in der Warmwasser-Betriebsart Auto
   wirkt, weisen darauf hin; ebenso ein Warmwasserprogramm, das nicht das
   aktive seines Kreises ist (wo das Gateway es meldet).
2. Tag bearbeiten: Uhrzeit oder Stufe eines Schaltpunkts ändern, ihn löschen
   oder einen hinzufügen, jeweils in den gemeldeten Grenzen. Oder einen Tag
   auf andere Tage kopieren.
3. Die Änderungen sammeln sich in einem Entwurf der ganzen Woche. Der letzte
   Schritt zeigt die geänderten Tage vorher und nachher. Erst dann wird die
   Woche gesendet.

Eine Heizungs- oder Warmwasserwoche wird so gespeichert wie
in der App: sortiert, ein Schaltpunkt mit gleichem Wert wie der vorige wird
mit ihm zusammengefasst, und haben der erste und der letzte Punkt der Woche
denselben Wert, entfällt der erste (der letzte gilt über das Wochenende
hinaus). Die Grenzen je Tag und je Woche zählen für diese geschriebene Woche;
ein überflüssiger zusätzlicher Punkt belegt also keinen Platz. Ein in der
Lesung doppelt vorhandener Schaltpunkt zur selben Zeit gilt mit seinem
späteren Eintrag und wird einmal geschrieben. Ändert das Speichern die Woche
auf eine dieser Arten oder mischt das Programm Temperaturstufen und
Temperaturen, sagt der letzte Schritt das, bevor etwas gesendet wird, und
„Nachher“ zeigt die Woche so, wie sie geschrieben wird. Ein zweimal zur
selben Zeit eingegebener Schaltpunkt wird weiter abgelehnt.

Direkt vor dem Senden wird das Programm erneut gelesen, bei einem Heizkreis
zusammen mit seiner Programmart. Weicht das Programm vom Stand im Dialog ab,
ist seine Art kein Stufenprogramm mehr oder lässt sie sich nicht lesen, wird
nichts gesendet, und der Dialog nennt den Grund. Die ganze Woche geht einmal als rohes
JSON-Array hinaus und wird zurückgelesen; das bestätigte Programm erscheint
sofort. Lehnt das Gateway ab, ändert sich nichts. Nach einer verlorenen
Antwort, einem Serverfehler oder einer angenommenen Anfrage mit unlesbarer
Antwort klärt nur das Lesen den Ausgang, nie ein zweites Senden; bis dahin
gilt das Programm als nicht aktuell. Die Erfolgsmeldung wiederholt die
bisherigen Schaltpunkte, damit man sie von Hand zurückstellen kann. Die
Diagnose zählt die Schreibvorgänge und die Schaltpunkte pro Tag, ohne
Uhrzeiten und Stufen.

Die Auswahl **Aktives Zeitprogramm** wechselt zwischen den Programmen A und
B. Sie entsteht nur, wenn das Gateway mindestens zwei Werte erlaubt und das
aktuelle darunter ist. Ein Programm A oder B, das sich nicht als Programm
lesen lässt, fehlt in den Optionen; das aktuelle bleibt angezeigt, die
Auswahl bleibt also bestehen. Die Optionen sind `a` und `b`; die gemeldeten Namen stehen in den Attributen
`program_names` und `program_name`. Mit nur einem Programm, wie an manchen
Wärmepumpen, gibt es keine Auswahl.

Wo das Gateway die Freigabe von Programm B eines Heizkreises
(`/heatingCircuits/{hc}/switchPrograms/enableB`) als schreibbar mit
mindestens zwei Werten meldet, setzt die Auswahl **Freigabe Zeitprogramm B**
(Konfiguration, standardmäßig deaktiviert) einen der gemeldeten Werte mit
einem Schreibvorgang und Rücklesen; danach wird das aktive Zeitprogramm des
Kreises erneut gelesen. Wie die übrigen Einstellungen eines Heizkreises wird
sie nicht geändert, solange ein Raumregler den Kreis führt (Regelungsart
`ISRC`), an einem Raumregler oder mit einem HMI800 HP Light nicht angeboten
und erst nach der Raumregler-Prüfung. Erwartet, an keiner echten Anlage
getestet.

Die Auswahl bietet jedes Programm an, das das Gateway
listet, wie die App; `HP_OPTIMIZED` erscheint als „Kein Zeitprogramm“,
weitere Werte wie gemeldet (klein geschrieben, nach `a` und `b`). Solange ein
solcher Wert aktiv ist, tragen die Sensoren der Programme A und B das
Attribut `active: false`, und der Dialog markiert beide als nicht aktiv. Die
Wahl eines anderen Werts als A oder B ist erwartet, an keiner echten Anlage
getestet. Der Sensor **Aktives Zeitprogramm** zeigt weiter den Rohwert.

Wo das Gateway das aktive Programm eines Warmwasserkreises meldet
(`/dhwCircuits/{dhw}/activeSwitchProgram`), erscheint es als Sensor, und eine
Auswahl **Aktives Zeitprogramm** (standardmäßig aktiviert) schaltet es mit
einem Schreibvorgang und Rücklesen um, wie die App. Ein iCom-Gateway liest
es bei der Suche der Anlage einmal je Warmwasserkreis, auch wo der Kreis es
nicht listet; die Antwort „nicht gefunden“ (HTTP 404) legt nichts an und wird
bis zur nächsten Suche nicht wieder gefragt. Andere Gateways lesen es nur,
wo es gelistet ist. Erwartet, an keiner echten Anlage getestet.

Antwortet ein Gateway auf die Programmliste eines Heizkreises
(`/heatingCircuits/{hc}/switchPrograms`) mit „nicht gefunden“ (HTTP 404),
lese ich Programm A (`.../switchPrograms/A`) direkt, einmal je Suche.
Antwortet es, arbeiten Sensor und Schaltpunktänderung wie bei einem
gelisteten Programm; fehlt es ebenfalls, entsteht nichts. Die Diagnose nennt
den Grund `switch_program_list_404` bei den direkten Lesungen. Erwartet, an
keiner echten Anlage getestet.

Das Ändern des Warmwasserprogramms A ist an einer Logatherm WLW186i-12 E
mit MX400 bestätigt: Ein in Home Assistant geänderter Schaltpunkt erschien in
der App des Herstellers, und das Zurückstellen dort erschien kurz darauf in
Home Assistant. Die Heizprogramme, die Auswahl des aktiven Zeitprogramms,
Programm B, iCom-Gateways und Programme mit absoluten Temperaturen sind nur
mit simulierten Daten getestet und bleiben erwartet, ungetestet.

#### Weitere Programmarten

Derselbe Dialog führt auch diese Programme auf, wo das
Gateway sie meldet:

| Programm | Pfad | Sollwerte | Änderbar, wenn |
|---|---|---|---|
| Heizprogramm A/B mit Temperaturen | `/heatingCircuits/{hc}/switchPrograms/A` (`B`) mit Programmart `absolute` | Temperatur als Text, etwa `"21.5"`; `"0.0"` ist aus | die Programmart `absolute` lautet; Bereich und Schritt kommen aus `switchPointMin`, `switchPointMax` und `switchPointResolution` oder sind 5 bis 30 °C in Schritten von 0,5, wo sie nicht gemeldet werden |
| Kühlprogramm | `/heatingCircuits/{hc}/cooling/switchPrograms/A` | `on` oder `off` | die Kühlstufe `cooling/temperatureLevels/on` des Kreises lesbar ist |
| Zonenprogramme | `/zones/{zone}/switchPrograms/heating` und `.../cooling` | Temperatur als Text (oder als Zahl, wie gelesen) | Bereich und Schritt gemeldet werden |
| Lüftungsprogramm | `/ventilation/zone1/switchPrograms/cp` | `min`, `red`, `nom`, `max`, `dem`, `off` | die Stufen als Verweise von `ventilationLevels` aufgeführt sind; nur diese werden angeboten |
| WDDW2-Warmwasserprogramm | `/dhwCircuits/dhw1/switchPrograms/program1` | Ganze Grad als Text oder `off` | `manualSetpoint` seinen Bereich meldet; das Gerät ist eingeschaltet, läuft im Zeitprogrammbetrieb und hat eine Zeitzone |
| Programme von Klimageräten (PointT-Gateway vom Typ `rac`) | `/airConditioning/switchPrograms/program1`, `program2` | Betriebsart, Temperatur und Lüfterstufe, etwa `cool 24.0 auto`, oder `off` | die Konfiguration des Programms lesbar ist; siehe [Klimageräte an einem PointT-Gateway](pointt-air-conditioners.md#schaltpunkte-ändern) |

Jedes davon braucht außerdem die gemeldeten Grenzen (`maxNbOfSwitchPoints`,
`maxNbOfSwitchPointsPerDay`, `switchPointTimeRaster`); Standardwerte nehme
ich dafür nie an. Nur das Programm eines Heizkreises mit Temperaturen nimmt
5 bis 30 °C in Schritten von 0,5, wenn das Gateway keinen Bereich oder Schritt
meldet; das Rücklesen nach dem Schreiben bestätigt, was der Kreis übernimmt.
Ein Programm ohne die Grenzen erscheint als Sensor, wird nicht zum Ändern
angeboten, und die Diagnose nennt den Grund.

Ich lese Programme tolerant und ändere sie nur in sauberer Form.
Ein Programm mit weiteren Feldern, Punkten mit weiteren Schlüsseln, einer
Zeit wie `360.0`, einer Temperatur in anderer Form (`"21"`, `"21.50"`,
eine JSON-Zahl im Heizkreis) oder mehr Punkten, als eine Änderung einhält,
wird angezeigt, aber nicht zum Ändern angeboten; die Diagnose nennt die Form
(`notes`). Auch ein Heizungs- oder Warmwasserprogramm ohne gemeldete Grenzen,
mit einem Schaltpunkt neben dem Zeitraster oder auf 24:00 erscheint, statt
verborgen zu bleiben: Der Sensor hat seinen Zustand und seine Schaltpunkte,
und der Dialog listet es als „nur Anzeige“ mit der Woche und dem Grund. Ein
Punkt auf 24:00 gilt ab Mitternacht und bleibt, wie gelesen. Ein doppelter
Punkt macht ein Heizungs- oder Warmwasserprogramm nicht schreibgeschützt
(siehe oben), ebenso wenig ein Kühl-, Zonen- oder Lüftungsprogramm: Auch dort
gilt der spätere Eintrag, und die Diagnose vermerkt ihn; bei den WDDW2- und
Klimageräte-Programmen schon. Ein Programm mit mehr Punkten als den eigenen
Grenzen des Gateways (je Woche oder je Tag) erscheint als nur Anzeige
(`program_over_limit`), statt verborgen zu bleiben; nur eine Liste mit mehr
als 504 Punkten wird nicht gelesen. Ein Punkt mit einem Tag, der kein
Wochentag ist, wird keinem Tag zugeordnet: Das Programm erscheint als nur
Anzeige (`point_unknown_day`), und der Sensor führt solche Punkte wie gelesen
im Attribut `unassigned_switch_points`. Ein Zeitraster von 0 zählt wie in
der App als 15 Minuten; Punkte neben diesem Raster lassen das Programm nur
Anzeige. Ein Raster wie `15.0` zählt als 15, größere Punktgrenzen des Gateways werden beim Ändern auf 168 je
Woche und 48 je Tag begrenzt, ein leeres Programm erscheint leer und Punkte
lassen sich hinzufügen, und die Warmwasserstufe `eco_plus` wird gelesen. Die
Auswahl des aktiven Programms A oder B braucht nur die angebotenen Programme
als Programme gelesen; das Gateway führt das gewählte selbst aus. Ein Punkt, der
sich gar nicht lesen lässt, verbirgt sein Programm weiterhin. Eine Temperatur
außerhalb des Bereichs oder neben dem Schritt wird abgelehnt, nie gerundet.
„Aus“ (`"0.0"`) bietet ein Heizkreis-Programm mit Temperaturen immer an, ein
Zonenprogramm nur, wo das Programm es schon enthält. Das Kühlprogramm wird nur
als Programm `A` geschrieben, die Heiz- und Kühlprogramme der Zonen getrennt.
Das WDDW2-Programm und die Klimageräte-Programme gehen als Objekt
`{"switchPoints": [...]}` hinaus, alle anderen als rohes Array. Ein WDDW2-Tag
ohne Punkte hat keinen Sollwert, und ein Klimagerät ist vor dem ersten Punkt
eines Tages aus; die anderen übernehmen den letzten Punkt des Vortags. Diese
beiden werden in der Form geschrieben, die die Geräte annehmen: Ein
WDDW2-`off` um 00:00 wird weggelassen, und ein Klimageräte-Tag nach einem Tag,
der mit eingeschaltetem Gerät endet, bekommt ein ausdrückliches `off` um 00:00
(es zählt zu den Grenzen).

Der Sensor eines Programms mit Temperaturen oder eines Zonenprogramms zeigt
die jetzt geplante Temperatur, ebenso ein WDDW2-Sensor; ein ausgeschalteter
Punkt zeigt keine Temperatur und das Attribut `scheduled: off`. Die
Attribute enthalten außerdem `allowed_levels` (Programme mit Stufen) oder
`min_setpoint`, `max_setpoint` und `setpoint_step`.

Ein Heizprogramm A/B, das Temperaturstufen und Temperaturen (als Text wie
`"21.5"`) mischt, lässt sich ansehen und ändern: Es braucht
den Verweis auf die Stufen seines Kreises, eine lesbare Programmart mit
bekanntem Wert (`level`, `levels` oder `absolute`), die sich bis zum
Schreiben nicht ändert, und die gemeldeten Grenzen. Sein Sensor zeigt die
geltende Stufe oder Temperatur (`"0.0"` als `off`) und hat die Attribute
`program_mode: mixed`, `allowed_levels`, `min_setpoint`, `max_setpoint` und
`setpoint_step`. Im Dialog nimmt ein Schaltpunkt eine Stufe oder über
**Temperatur …** eine Temperatur. Erwartet, an keiner echten Anlage getestet.
Die Art des Sensors wird beim Anlegen festgelegt: Wird ein Programm später
zu einem reinen Temperaturprogramm, zeigt der Sensor bis zum Neuladen der
Integration keinen Zustand.

#### Programmart

Die Programmart eines Heizkreises (Temperaturstufen oder Temperaturen,
`switchProgramMode`) lässt sich im Zeitprogramm-Dialog ändern, wie in der App:
Die Liste bietet **Programmart ändern** an, wo das Gateway die Art als
schreibbar meldet und eine Art der anderen Sorte listet. Der nächste Schritt
verlangt eine ausdrückliche Bestätigung: Die Heizungsanlage liest danach jeden
Schaltpunkt der Programme A und B mit der neuen Art; umgerechnet wird nichts.
Gesendet wird nur die Art, einmal, vorher frisch gelesen und danach
zurückgelesen; dann werden die Programme A und B einmal gelesen, und der
Dialog öffnet Programm A so, wie die Heizungsanlage es meldet. Hat sich die
Art inzwischen geändert, wird nichts gesendet.
Erwartet, an keiner echten Anlage getestet.

Keines dieser Programme wurde an einer echten Anlage gelesen oder geändert:
Ihre Formen, ihr Lesen und Schreiben sind erwartet, ungetestet. Eine
Diagnosedatei einer solchen Anlage zeigt die Form (Schlüsselnamen und
Werttypen, nie Werte) und hilft, sie zu bestätigen.

#### Wochenansicht

Der Wochenschritt des Dialogs (und die RRC-Programmansicht) zeigt die Woche
als nur lesende Tabelle: sieben Tage von Mitternacht bis Mitternacht, ein
Abschnitt je Schaltpunkt mit Stufe oder Temperatur als Text und Farbe, der
Übertrag vom Vortag markiert. Ein RRC-Tag ohne Schaltpunkte wird so
bezeichnet, nicht als aus. Geändert wird weiter über die Dialogschritte.
Lädt die Ansicht nicht, bleibt der bisherige Text. Die Zeiten sind die der
Uhr der Heizungsanlage.

#### Programmnamen

Die Namen der Programme A und B (`switchPrograms/nameA`, `nameB`) werden
nach ihrem `valueConfig` dekodiert, sodass ein Base64-Name als Text
erscheint. Meldet das Gateway einen Namen als schreibbar mit vollständiger
Kodierung (`charset`, `codingType` `base64` oder `ascii`, `maxLength`),
ändert ihn die Text-Entität **Name des Zeitprogramms** (Kategorie
Konfiguration; standardmäßig aktiviert). Der Name
wird vor dem einzigen Schreiben frisch gelesen und verglichen; zurückgelesen
wird der dekodierte Name. Zu lange Namen und Zeichen, die die Kodierung nicht
fasst, werden abgelehnt; ein leerer Name wird nicht gesendet. Programmnamen
(A/B) lassen sich nur an K30/K40-Gateways ändern. An einem iCom-Gateway werden
sie nicht zum Ändern angeboten, wie auch in HomeCom Easy und MyBuderus.
Erwartet, ungetestet an einer echten Anlage.

An K30/K40-Gateways, die einen Kreisnamen (`/heatingCircuits/{hc}/name`,
`/dhwCircuits/{dhw}/name`) als schreibbar mit vollständiger Kodierung melden,
ändert eine standardmäßig deaktivierte Text-Entität
**Kreisname** den in der Heizungsanlage gespeicherten Namen, in der
gemeldeten Kodierung und nach denselben Regeln (ein UTF-16-Name bleibt bei
Zeichen aus einer Code-Einheit). Der Gerätename folgt dem dekodierten Namen,
sofern das Gerät in Home Assistant nicht umbenannt wurde. Ein Name gelangt
nie ins Log oder in die Diagnose. Nicht an iCom-Gateways und Raumreglern.
Erwartet, an keiner echten Anlage getestet.

Ein Kreisname, den das Gateway als schreibbar meldet, wird
wie die Programmnamen alle fünf Minuten gelesen (alle 15 Minuten, solange
alle seine Entitäten deaktiviert sind). Ein in der
App geänderter Name erscheint damit ohne Neuladen, und eine Änderung in Home
Assistant vergleicht mit dem aktuellen Namen.

#### Aktion `bosch_buderus_heating.set_switch_points`

Diese Aktion setzt die Schaltpunkte eines oder mehrerer
Programm-Sensoren aus Automationen und Skripten:

```yaml
action: bosch_buderus_heating.set_switch_points
target:
  entity_id: sensor.heating_circuit_1_time_program_a
data:
  mode: replace_days  # or replace_week (default)
  switch_points:
    - {day: sa, time: "08:00", level: comfort2}
    - {day: sa, time: "22:30", level: eco}
  validate_only: false
response_variable: result
```

`level` ist eine Stufe (Attribut `allowed_levels`) oder bei
Programmen mit Temperaturen eine Zahl wie `21.5`. Anführungszeichen sind in
YAML am sichersten; ein `on`/`off` oder eine Zeit wie `22:00` ohne
Anführungszeichen, die YAML zu einem Wahrheitswert bzw. einer Zahl macht,
werden ebenfalls verstanden. `expected` (optional) führt die Schaltpunkte
auf, die das Programm jetzt enthalten muss; sonst wird nichts gesendet.
Grundlage jeder Änderung ist eine frische Lesung des Programms; direkt vor dem einzigen PUT wird das Programm ein zweites
Mal gelesen, eine Änderung dazwischen sendet nichts. Es gelten dieselben
Regeln wie im Dialog. Die Antwort enthält je Ziel `result` (`sent`,
`unchanged`, `validated`), `confirmed` sowie die bisherigen und neuen
Schaltpunkte nach Wochentag, nie Pfade oder Kennungen. Eine Heizungs- oder Warmwasserwoche
wird wie oben beschrieben geschrieben; die neuen Schaltpunkte sind die
geschriebenen, und `merged_switch_points` nennt die Anzahl der
zusammengefassten Punkte (nur, wenn es welche gab). In einem Programm mit
Stufen und Temperaturen ist `level` eine Stufe oder eine Zahl. Mehrere Ziele werden nacheinander
bearbeitet; ein Fehler macht einen Erfolg nicht rückgängig. Nichts wird
automatisch wiederholt; eine Automation, die einen Aufruf wiederholt, tut das
auf eigene Verantwortung.

Programm-Sensoren schreibbarer Programme sind beim ersten Anlegen
standardmäßig aktiviert, damit die Aktion ihre Ziele findet; bestehende
Entitäten behalten ihren Zustand. Die Aktion ist nur mit simulierten Daten
getestet; das Schreiben dahinter ist das des Dialogs.

<!-- site:heating-2-de -->

### Warum liegt der Vorlauf über dem Sollwert?

Während eine Wärmepumpe heizt, liegt ihr Vorlauf oft einige Kelvin über dem
aktuellen Vorlauf-Sollwert. Der Sensor **Vorlauf über Sollwert
(berechnet)** zeigt diese Differenz (siehe
[berechnete Werte](calculated-values.de.md#laufzeit-je-start-und-vorlauf-über-sollwert)).
Bei mildem Wetter ist das meist normal.
An einer echten Anlage, einer Luft-Wasser-Wärmepumpe mit einem
Fußbodenheizkreis und Puffer, zeigten die Messwerte über mehrere milde Tage
(etwa 4 bis 11 °C außen):

- **Mindestleistung:** Der Verdichter lief fast die ganze Heizzeit mit
  seiner kleinsten Drehzahl. Schon diese kleinste Leistung war mehr Wärme,
  als die Heizkurve verlangte; das Wasser erwärmte sich, bis der Fußboden
  die Wärme abnahm. Der Vorlauf pendelte sich etwa 1 bis 3 K über dem
  Sollwert ein (typisch etwa 2,4 K). Stieg oder sank der Sollwert um 1 K,
  änderten sich weder die Drehzahl noch der Vorlauf.
- **Abschalten:** Die Wärmepumpe schaltete ab, wenn der Vorlauf etwa 4 K
  über dem Sollwert lag.
- **Einschalten:** Sie startete erst wieder, nachdem sich die
  Unterschreitung des Sollwerts über die Zeit aufsummiert hatte
  (Gradminuten, dort etwa 40 K·min). In diesem Moment lag der Vorlauf nur
  1 bis 2 K unter dem Sollwert.
- **Heizkreispumpe und Raumthermostate:** Schlossen viele Raumthermostate
  ihre Ventile, förderte die Heizkreispumpe weniger Wasser, der Vorlauf
  stieg schneller und die Wärmepumpe schaltete nach kurzer Laufzeit ab. Die
  meisten kurzen Laufzeiten kamen daher, nicht vom Sollwert.

Eine tiefere Heizkurve senkt den Vorlauf bei mildem Wetter also nicht; sie
rückt vor allem den Abschaltpunkt näher, und die Wärmepumpe schaltet öfter
ab. Wird es kälter und braucht das Haus mehr als die Mindestleistung, dreht
der Verdichter höher und die Differenz wird kleiner. Ein- und
Abschaltschwellen und die Mindestdrehzahl sind Reglereinstellungen, die die
Schnittstelle nicht anbietet (nächster Abschnitt). Die Werte stammen von
einer Anlage; andere Modelle und Einstellungen können sich anders verhalten.

### Werte nur im Servicemenü

Manche Einstellungen werden im Servicemenü des Reglers vorgenommen, meist
vom Fachbetrieb. Bei Wärmepumpen mit K30/K40-Gateway bietet die
Schnittstelle der Integration (Cloud und lokal) sie nicht an; die
Integration kann sie daher weder anzeigen noch ändern:

- die **minimale Vorlauftemperatur** eines Heizkreises (die maximale
  Vorlauftemperatur ist verfügbar, wo die Anlage sie meldet);
- der **Solldruck der Heizkreispumpe** (PC1): Weder die Reglersignale noch
  die lokalen oder Cloud-Ressourcen einer echten Anlage melden einen;
- die **Grenzen des Zuheizers**, etwa seine maximale Leistung, seine
  Verzögerung oder die Außentemperatur, unter der er helfen darf;
  Betriebsart, Status und Leistung sind verfügbar, wo gemeldet;
- das **Ladedelta** des Warmwassers, also wie weit der Speicher abkühlt,
  bevor die Ladung startet; die Warmwassertemperaturen, die die Anlage
  meldet, bleiben verfügbar;
- die **Gebäudeart**, mit der der Regler die Außentemperatur dämpft;
- die **Ein- und Abschaltschwellen** der Wärmepumpe (Gradminuten,
  Überhöhung) und ihre Mindestdrehzahl.

Raumregler der RRC-2.0-Plattform melden ihre Heizkurve und beide
Vorlaufgrenzen selbst (siehe [Raumregler](room-controllers.md)), und
iCom-Gateways melden die Heizkurve eines Kreises (siehe
[oben](#heizkurve-raumeinfluss-und-regelungsart-eines-kreises));
Hybridanlagen mit Hybridmanager melden ihren Bivalenzpunkt.
