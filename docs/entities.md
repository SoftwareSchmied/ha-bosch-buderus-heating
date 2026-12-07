<!-- site:catalog -->

# Entities and polling

<a id="new-pointt-controls-in-the-development-version"></a>

<a id="new-pointt-controls-in-beta7"></a>

## PointT controls in 0.8.2

The following combined entities are included in stable **0.8.2**. I introduced
them in **0.8.2-beta.7**.
They are not included in the published 0.8.2-beta.6 or 0.8.1 packages.
These PointT entities are separate from the additional-cloud device families
described below.

| Entity | Sources in the same discovered circuit | Supported commands |
| --- | --- | --- |
| Heating-circuit climate | `operationMode`, `manualRoomSetpoint`, `currentRoomSetpoint`, `temporaryRoomSetpoint`, valid `roomtemperature` and known heating context; on K30/K40 also `cooling/operationMode` and `cooling/roomTempSetpoint` | Offered Off, Heat/manual and Auto modes; manual target in manual mode; in Auto mode a temporary target where the circuit offers a writable temporary setpoint. On K30/K40 a cooling circuit shows its cooling side (off, cool, auto, as offered); an iCom circuit without an off mode is switched off with the setpoint 0 ([heating controls](heating-controls.md)) |
| Clear temporary setpoint (button) | `temporaryRoomSetpoint`, `operationMode` | Writes -1 to end an active temporary setpoint in Auto mode; since 0.9.2 also where the reported limits leave -1 out, then created disabled |
| PointT hot water | `actualTemp`, `currentSetpoint`, `operationMode`, the temperature levels | Offered, understood operating modes; since 0.9.3-beta.7 a temperature control for the level active now ([hot water](pointt-hot-water.md#temperature-control)) |

The combined entities use existing polling data and remain on the same appliance
device. They can appear during polling when their required capabilities become
usable. Existing number and select entities keep their IDs and user settings;
the heating mode, manual target and hot-water mode controls move to
**Configuration**. Numeric controls use input fields instead of sliders.

Since 0.9.2 every number entity that holds a temperature (setpoints, levels,
supply limits, outdoor thresholds, the boost temperature) has the device class
*temperature*; the temperature offset of a room controller's radio device is a
*temperature difference*. Home Assistant shows these settings in the
temperature unit of your installation. The integration converts the step with
them (0.5 °C becomes 0.9 °F) and sends a value set in °F as the nearest step
in the gateway's unit, as the thermostats do. On installations with °F,
automations and scripts that set these numbers now use °F values; please
check them after the update. Entity IDs, unique IDs and enablement stay as
they were.

Since 0.9.3 a gateway that reports a temperature in Fahrenheit (`F`, `°F`,
`ºF`) gets the same temperature sensors as one in Celsius; Home Assistant
converts the reading to the unit of your installation, and the firmware
repair no longer counts Fahrenheit as an incompatible unit. Kelvin is no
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

The Beta.6 [Midea Climate Series package](bacon-air-conditioners.md) adds one
native climate entity per identified device, with its offered mode, target,
fan and swing controls. Physical-device confirmation is outstanding.
Two timer numbers and six lifetime energy sensors per unit (the energy
sensors disabled by default, the timers enabled by default since
0.9.3-beta.8) are added in 0.9.2-beta.3; they are expected to work but untested on a
real unit.

Air conditioners that are their own PointT gateway (device type `rac`)
get one enabled climate entity named after the device and, disabled by
default, switches for full power, sleep mode, frost-protection heating
and air purification, the select spot air direction, switch-on and
switch-off timers, the schedule switch, the active schedule select, the
button to end a temporary override, the diagnostic binary sensor
solar operation and one schedule sensor per program (the target of the
action `set_switch_points`). Unique IDs follow `<gateway>:airConditioning:<path>`
(`<gateway>:airConditioning:climate` for the climate entity,
`<gateway>:pv:enable` for the solar state). Expected, untested on a real
installation; see [air conditioners on a PointT gateway](pointt-air-conditioners.md).

The Beta.6 [Midea/RWH water-heater package](bacon-water-heaters.md) adds one
native water heater per identified device and optional read-only status
indicators. Physical-device checks and additional actions remain open.

The Beta.6 [Bacon foundation](bacon-connection.md) adds a separate
diagnostic connection entity for each explicitly selected additional cloud
device. Measurements and controls depend on the implemented family adapter.
Beta.6 also includes the [Air-family fans](bacon-air-purifiers.md) and
[Dry-family dehumidifiers](bacon-dehumidifiers.md); physical checks remain open.

This list documents the state observed on a real installation on August 16,
2026. The integration creates entities dynamically, so other systems may expose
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
its name and keeps it afterwards. Since 0.9.3-beta.8 a new installation gets
the entity IDs of the current names; up to 0.9.3-beta.7 a renamed control or
reading kept the entity ID of its earlier name (for example
`number.…_hc_1_boost_duration` for *Heating circuit 1 – Boost duration*, now
`number.…_heating_circuit_1_boost_duration`).

An existing installation gets the same entity IDs once, at the first start
with 0.9.3-beta.8 or later: every entity whose entity ID is still exactly the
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
nothing changes any more. The cloud readings named after 0.9.3 (up to then
disabled readings without a name, such as the target supply temperature of a
heating circuit) keep their entity ID, also within these 30 days. An entity ID made from a name in another language
than the one Home Assistant uses now stays, as Home Assistant only keeps the
name of the last start.

*Deutsch:* Home Assistant bildet die Entity-ID einer neuen Entität aus
Gerätenamen und Namen und behält sie danach. Seit 0.9.3-beta.8 bekommt eine
neue Installation die Entity-IDs der aktuellen Namen; bis 0.9.3-beta.7 behielt
ein umbenanntes Steuerelement oder eine umbenannte Messung die Entity-ID ihres
früheren Namens. Eine bestehende Installation bekommt dieselben Entity-IDs
einmalig beim ersten Start mit 0.9.3-beta.8 oder neuer: Jede Entität, deren
Entity-ID noch genau die ist, die Home Assistant aus ihrem früheren Namen
gebildet hat (mit dem Gerätenamen und, wo Home Assistant ihn davorgesetzt hat,
dem Bereich, sowie ihrer Nummer wie `_2`), wechselt auf die Entity-ID ihres
aktuellen Namens, auch deaktivierte Entitäten; ein neuer Gerätename der
Integration kommt dabei mit. Der Registry-Eintrag bleibt derselbe, Einstellungen,
Bereich, Verlauf und Langzeitstatistik ziehen mit. Selbst gesetzte Entity-IDs
bleiben, ebenso eine Entity-ID, deren neue schon eine andere Entität oder schon
einen eigenen Verlauf hat (etwa von einer früher entfernten Entität; Home
Assistant führt zwei Verläufe nicht zusammen). Eine Reparaturmeldung listet jede
Änderung (alt → neu) und getrennt jede wegen Belegung behaltene Entity-ID; ab
mehr als 50 Einträgen kommt eine Meldung in nummerierten Teilen. Automationen, Skripte, Dashboards und Vorlagen mit
einer alten Entity-ID brauchen die neue. Das Energie-Dashboard passt Home
Assistant bei einer geänderten Entity-ID nicht an: Wähle dort die
Energiequellen und Geräte mit geänderter Entity-ID neu aus; Verlauf und
Statistik bleiben erhalten. Das läuft einmal je
Konfigurationseintrag; Entitäten, die innerhalb von 30 Tagen zurückkommen,
folgen ebenfalls, danach ändert sich nichts mehr. Die nach 0.9.3 benannten
Cloud-Messwerte (bis dahin deaktivierte Messwerte ohne Namen, etwa die
Vorlauf-Solltemperatur eines Heizkreises) behalten ihre Entity-ID, auch
innerhalb dieser 30 Tage.

The live comparison on August 16, 2026 processed all 94 reference-advertised
readable resources without parser errors. The final entity count is dynamic
and also includes any available documented status paths that the gateway does
not advertise in that tree.
Measurements, states, energy counters, and long-term values useful in daily
operation are enabled by default. Technical, sensitive, and control-duplicate
sensors are created disabled by default. Since 0.9.3-beta.8 the everyday
controls are enabled by default as well (boost, cooling and season settings,
silent mode, pool, hybrid strategy and tariff optimisation, the modes and
levels of iCom systems on an EMS1 or CAN bus, WDDW2, the room controller's
fireplace, absence and window settings, air conditioner functions, wallbox
charging); installer and expert settings (heating curve and supply limits,
valve calibration, hydraulic balancing, offsets, energy prices and tariff
setpoints, wallbox load management) stay disabled. An existing installation
gets these controls enabled once with the update, unless you disabled them
yourself; with "Enable newly added entities" switched off for the entry,
nothing changes. Unknown manufacturer extensions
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
shown from either access, and since 0.9.3-beta.8 also a heat source's own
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
- Since 0.9.3-beta.7 the sensor of a value that also has a control on the same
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
- **Controls (since 0.9.3-beta.8):** a control is enabled when it is part of
  everyday operation (a setting for the user of the system rather than for
  the installer, or confirmed on a real installation) and a wrong value
  carries no high risk. Installer and expert settings, safety
  functions and settings whose meaning is unclear stay disabled: the heating
  curve and the supply limits, the maximum supply temperature, valve
  calibration, hydraulic balancing, temperature offsets, energy prices and
  tariff setpoints, the open window detection of a heating circuit, wallbox
  load management and the WDDW2 power, safety temperature and system of
  units. An existing installation gets the newly enabled controls once with
  the update to 0.9.3-beta.8: only entities the integration had disabled are
  enabled, an entity you disabled yourself stays disabled, and with "Enable
  newly added entities" switched off for the entry nothing changes. A control
  you disable afterwards stays disabled.
- **Disabled from 0.9.0, depending on the system:** entities that only
  repeat another one on this system. With exactly one heat source, the
  total starts (`/heatSources/numberOfStarts`) and the total system run time
  (`/heatSources/workingTime/totalSystem`) are the counters of that heat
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
- **No entity:** Wi-Fi and network data, identifiers, license text,
  credentials, names, free text without declared values, lists, structures and
  configuration that feed other features.

Example of an avoided duplicate: **Heating circuit 1 – Manual setpoint** is
available as an active number control. The additional read-only sensor for the
same PointT path remains disabled by default.

Open a disabled entity under **Settings → Devices & services → Entities** to
enable it. An entity deliberately enabled by the user is not disabled again by
an integration update.

*Deutsch:* Seit 0.9.3-beta.8 sind die Steuerelemente des Alltags standardmäßig
aktiviert: Einstellungen für die Nutzer der Anlage statt für Installateure
oder solche, die an einer echten Anlage bestätigt sind, sofern ein falscher
Wert kein hohes Risiko hat. Einstellungen für
Installateure und Fachleute, Sicherheitsfunktionen und Werte mit unklarer
Bedeutung bleiben deaktiviert (Heizkurve und Vorlaufgrenzen, maximale
Vorlauftemperatur, Ventilkalibrierung, hydraulischer Abgleich,
Korrekturwerte, Energiepreise und Tarif-Sollwerte, Fenster-offen-Erkennung
eines Heizkreises, Lastmanagement der Wallbox, Gerät aus, Verbrühschutz und
Einheiten eines WDDW2). Eine vorhandene Installation bekommt die neu
aktivierten Steuerelemente einmalig mit dem Update auf 0.9.3-beta.8: Nur von
der Integration deaktivierte Entitäten werden aktiviert, selbst deaktivierte
bleiben aus, und ist „Neu hinzugefügte Entitäten aktivieren“ für den Eintrag
ausgeschaltet, ändert sich nichts. Ein danach deaktiviertes Steuerelement
bleibt deaktiviert.

**After an update:** Home Assistant applies the default of an entity only when
it first registers it. An entity the integration created disabled is
therefore enabled by an update once its default becomes enabled, before the
entities are added (0.9.3-beta.7 did this, for example, for the power demand
of the room controllers). This never happens to an entity you disabled
yourself, and nothing is enabled while **Enable newly added entities** is
switched off in the system options of the entry. An update never disables an
entity whose default becomes disabled; it stays as it is.

*Deutsch:* Home Assistant übernimmt die Voreinstellung einer Entität nur, wenn
es sie zum ersten Mal einträgt. Eine Entität, die die Integration deaktiviert
angelegt hat, schaltet ein Update deshalb ein, sobald ihre Voreinstellung
„aktiviert“ wird, bevor die Entitäten hinzukommen (0.9.3-beta.7 tat das zum
Beispiel beim Leistungsbedarf der Raumregler). Eine Entität, die du selbst
deaktiviert hast, bleibt deaktiviert, und solange **Neu hinzugefügte Entitäten
aktivieren** in den Systemoptionen des Eintrags ausgeschaltet ist, wird nichts
eingeschaltet. Ein Update deaktiviert nie eine Entität, deren Voreinstellung
„deaktiviert“ wird; sie bleibt, wie sie ist.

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

In 0.8.1-beta.1, a valid read-only `/devices/{reported-id}/productName` or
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

Up to 0.9.0-alpha.6 these sensors were named "PointT API requests total",
"PointT API requests – last hour" and "PointT API response time – last
hour". Existing sensors keep their entity IDs (for example
`sensor.pointt_api_requests_total`) and a name you set yourself; only new
installations get entity IDs from the new names.

Bulk calls, single reads, fallback reads, writes, and retries are counted by
the HTTP transport. A retry therefore adds another request. The full sanitized
recent-attempt list is available in downloaded Home Assistant diagnostics, not
as entity attributes. See [Diagnostics and request metrics](diagnostics.md).

Since 0.9.0-alpha.2 these sensors check their values once a minute and write a
new state only when a shown value changed, at most once per minute; the last
counts are written when Home Assistant stops. The observation time and the
per-category counters (by category, method, type, status and outcome) are
still shown as attributes but no longer recorded, which keeps the database
much smaller. The total request sensor starts again at zero with each start
of the integration; its `last_reset` is that start, so its statistics do not
treat the new start as a drop.

## Gateway reachable

Each gateway has a diagnostic binary sensor **Gateway reachable** (device class
connectivity, unique ID `<gateway>:gateway_reachable`), added in 0.9.3. It is
enabled by default: it only shows a state, sends no request of its own and
writes nothing, like the other status sensors that are enabled by default. Its
purpose is an alert when a gateway hangs, without relying on other entities
turning `unavailable`.

| Access | On | Off | Unknown |
|---|---|---|---|
| Cloud | the last refresh got readings of the gateway | the cloud did not answer usably: a gateway or PointT error, a timeout, no answer, or the protection pause after repeated errors | the sign-in service did not answer, a new sign-in is required, a rate-limit pause, or the cloud access is stopped or not in use |
| Local | the local access is ready | it is paused or unavailable | it is starting, needs a new token or must confirm a changed certificate, or there is no local access |

With both accesses the sensor is on when either one answers, otherwise off when
either one does not answer, otherwise unknown. The attributes `cloud` and
`local` show the state of each access (cloud: `reachable`, `not_answering`,
`sign_in_unavailable`, `sign_in_required`, `paused`, `not_in_use`; local: `ready`,
`not_ready`, `starting`, `certificate_changed`, `paused`, `sign_in_required`), and `cloud_failure` the category of
the last failed cloud refresh while the cloud does not answer. The sensor never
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
| Gateway ID (disabled; before 0.9.1 *Gateway UUID*, the value is the gateway number) | Diagnostic sensor | `/gateway/uuid` | No | No | startup only |
| Date and time | Diagnostic sensor | `/gateway/dateTime` | No | Only with the action **Set gateway clock** where the gateway reports the clock as writable, since 0.9.3-beta.7 (expected, untested; see [heating controls](heating-controls.md#gateway-readings-update-and-clock)) | 15 min |
| Software family (before 0.9.1 *Sw Prefix*) | Diagnostic sensor | `/gateway/swPrefix` | No | No | startup only |
| Data processing status (disabled) | Diagnostic sensor | `/gateway/dataProcessing/status` | No | No | startup only |
| Time zone | Diagnostic sensor | `/gateway/tzInfo/timeZone` | Yes | No | 5 min |
| Automatic updates, Last update check, Last update (disabled; from 0.9.2-beta.3) | Diagnostic sensors | `/gateway/update/enabled`, `lastCheck`, `lastUpdate` | No | No | 15 min |
| LED switch-off time (disabled; from 0.9.2-beta.3, only on gateways that report it) | Diagnostic sensor | `/gateway/leds/inactivityTimeout` | No | No | 15 min |
| Gateway clock deviation (calculated; disabled; from 0.9.2-beta.3) | Diagnostic sensor, seconds | `/gateway/DateTime` against the time of Home Assistant | No | No | 15 min |
| Software update – current progress | Diagnostic sensor | `/gateway/update/status` → `progress.cur_percent` | No | No | 15 min |
| Software update – current step | Diagnostic sensor | `/gateway/update/status` → `progress.cur_step` | No | No | 15 min |
| Software update – total steps | Diagnostic sensor | `/gateway/update/status` → `progress.nsteps` | No | No | 15 min |
| Software update – progress | Diagnostic sensor | `/gateway/update/status` → `progress.percent` | No | No | 15 min |
| Software update – status | Diagnostic sensor | `/gateway/update/status` → `status.value` | No | No | 15 min |
| System: Software update – status, progress, current and total steps (disabled; from 0.9.3-beta.8, where the cloud answers them) | Diagnostic sensors | `/system/update/status` → `status.value`, `progress.*` | No | No | 15 min |
| System: Software update report (disabled; from 0.9.3-beta.8, where the cloud answers it): the result of the last update (successful, failed or cancelled); attributes `module_count` and `modules` (at most 8, each with result, previous software version, status code, time and number of log entries). The gateway ID, the module and distribution IDs and the log texts of the report are never shown; the diagnostics leave the report out, and the stored list of discovered readings keeps only the shown fields | Diagnostic sensor | `/system/update/report` | No | No | 1 h |
| Firmware version | Diagnostic sensor | `/gateway/versionFirmware` | No | No | startup only |
| Firmware | Update entity | firmware update list (`firmwareUpdates`, no resource path) | No | No | 10 min after start, then 6 h |
| Hardware version | Diagnostic sensor | `/gateway/versionHardware` | No | No | startup only |
| Current heat demand | Sensor | `/heatSources/actualHeatDemand` | No | No | 60 s |
| Current modulation | Sensor | `/heatSources/actualModulation` | No | No | 60 s |
| Central heating status | Diagnostic sensor | `/heatSources/chStatus` | No | No | 60 s |
| Compressor status (with a local access also from the refrigerant circuit status, see [observation pairs](observation-pairs.md#verified-pair-catalog)) | Sensor | `/heatSources/compressor/status` | No | No | 60 s |
| Compressor electric power (from 0.9.3-beta.8, only where the cloud answers it; with a local access the existing local entity of the same name stays, and cloud and local reading are a [pair](observation-pairs.md#verified-pair-catalog): **Use local values for existing entities** decides which one it shows) | Sensor, W | `/heatSources/compressor/powerElecActual` | No | No | 60 s |
| Auxiliary heater power (from 0.9.3-beta.8, only where the cloud answers it; with a local access as above; calculated by the controller, not measured, see [Auxiliary heater values are calculated](#auxiliary-heater-values-are-calculated)) | Sensor, W | `/heatSources/eHeater/powerElecActual` | No | No | 60 s |
| Auxiliary heater modulation (up to 0.9.3 a disabled reading without a name; only where the cloud answers it in %; expected, untested on a real installation) | Diagnostic sensor, % | `/heatSources/additionalHeater/powerElecActualModulation` | No | No | 60 s |
| Fallback operation (as above; the text as reported) | Diagnostic sensor | `/heatSources/fallbackOperation/status` | No | No | 60 s |
| Hybrid control type (disabled; as above; the text as reported) | Diagnostic sensor | `/heatSources/hybrid/controlType` | No | No | 15 min |
| Low loss header temperature (as above; °C) | Diagnostic sensor, °C | `/heatSources/hybrid/llhTemperature` | No | No | 60 s |
| Outdoor unit system pressure (as above; a pressure unit) | Diagnostic sensor, bar | `/heatSources/hybrid/oduSystemPressure` | No | No | 60 s |
| Primary pump modulation (from 0.9.4, up to then a disabled reading *CHpump Modulation*; the pump at the heat source of an iCom heat pump; with an iCom access also read locally where the cloud refuses it) | Diagnostic sensor, % | `/heatSources/CHpumpModulation` | No | No | 60 s |
| iCom readings the cloud refuses (from 0.9.4, #157): read by a local iCom access where the cloud's discovery refused them (403, 404) or never reached them, for the entity the cloud's reading would have (same unique ID; a cloud that answers later continues it); a system without a cloud reads them with its tree. Enabled: *Pump modulation* (per heating circuit, %), *Heat source supply temperature* and *Heat source supply setpoint* (°C), *Low loss header temperature* (`/system/sensors/temperatures/switch`, °C), *Circuit status* (per heating and hot water circuit, the text as reported), *Operating time* (per hot water circuit), *Heating operating time* and *Auxiliary heater operating time* (minutes shown in hours, growing totals), *Water flow* (per hot water circuit, L/min). Expected, untested with values on a real installation | Diagnostic sensors | `/heatingCircuits/<hc>/{pumpModulation,status}`, `/heatSources/{applianceSupplyTemperature,supplyTemperatureSetpoint}`, `/system/sensors/temperatures/switch`, `/dhwCircuits/<dhw>/{status,workingTime,waterFlow}`, `/heatSources/workingTime/{centralHeating,secondBurner}` | No | No | local: 60 s (measured values), 5 min (texts, operating times) |
| Further iCom readings the cloud refuses (disabled; as above): *Appliance supply temperature*, *Modulation setpoint* and *Power setpoint* (%), *Fan speed setpoint* (rpm), *Nominal heating power* and *Nominal hot water power* (kW), *Chimney sweeper mode*, a heat source's own *Modulation* and *Heat source active*, *Fast heat-up factor* (%) and *Room setpoint temperature* (°C) per heating circuit, *Minimum outdoor temperature* (°C), *System variant* and *Energy monitoring consumption* (kWh, a recording set on the appliance, no growing total). Settings among them are shown only, never changed. No entity: access data, lists and structures (`delayTimer`, `hs1/info`); the other energy monitoring settings since 0.9.4 below | Diagnostic sensors | `/system/appliance/actualSupplyTemperature`, `/heatSources/{burnerModulationSetpoint,powerSetpoint,fanSpeed_setpoint,nominalCHPower,nominalDHWPower,ChimneySweeper}`, `/heatSources/<hs>/{actualModulation,flameStatus}`, `/heatingCircuits/<hc>/{fastHeatupFactor,temperatureRoomSetpoint}`, `/system/{minOutdoorTemp,systemType}`, `/heatSources/energyMonitoring/consumption` | No | No | local: 15 min |
| iCom readings named in 0.9.4 (#166; up to then disabled readings without a name, such as *Supply Temperature Setpoint*; the entity IDs stay). Enabled: *Supply temperature setpoint* per heating circuit (°C; the states `off_heat` and `off_cool` of a circuit switched off show unknown with `reported_state: off`), *Hot water temperature 2* (°C, the second hot water sensor of a boiler), *Heat source current power* (kW, the total; with a single heat source the same as its own *Current power*), *Current heating power* and *Current hot water power* (kW) and *Heat source flue gas temperature* (°C, beside the system's flue gas reading; `open` and `short` of its state list show unknown). An installation that had one of these disabled by the integration gets it enabled once with the update, unless *Enable newly added entities* is switched off; one you disabled stays so. Disabled, with an unclear meaning and named after the path, shown in their unit only: *Burner power setpoint* (kW), *Gas air pressure* (Pa, also below 0), *Energy monitoring tank level*, *minimum tank level* and *maximum tank level* (kWh, no growing total), *Energy monitoring correction factor* (no unit) and *Energy monitoring start time* (the text as reported). Settings among them are shown only, never changed. Shown where the cloud offers them; with a local iCom access also read locally where the cloud refuses them (as above), and a system without a cloud reads them with its tree. Expected, untested with values on a real installation | Diagnostic sensors | `/heatingCircuits/<hc>/supplyTemperatureSetpoint`, `/heatSources/{actualPower,actualCHPower,actualDHWPower,chimneyTemperature,burnerPowerSetpoint,gasAirPressure}`, `/heatSources/energyMonitoring/{tankLevel,minTankLevel,maxTankLevel,correctionFactor,startDateTime}`, `/system/sensors/temperatures/hotWater_t2` | No | No | 60 s, like a circuit's supply temperature (the energy monitoring values: 15 min); local: 60 s (enabled), 15 min (disabled) |
| Power constraint states (from 0.9.3-beta.8, only where the cloud answers them): the domains a power limitation affects and every other power constraint state, with the names, states and defaults of the same [local readings](#readings-only-the-local-access-provides) (silent mode and utility power block enabled, all others disabled; the meaning of the states is expected, untested on a real installation); with a local access the existing local entity stays and the cloud reading is its second source | Sensor, state | `/system/powerConstraints/affectedDomain/…`, `/system/powerConstraints/…/status` | No | No | 60 s (`…/status`), 15 min (domains) |
| Auxiliary-heater status | Sensor | `/heatSources/Source/eHeater/status` | No | No | 60 s |
| Primary auxiliary-heater status | Sensor | `/heatSources/additionalHeater/primary/status` | No | No | 60 s |
| Auxiliary-heater operation mode | Diagnostic sensor (disabled) and select | `/heatSources/additionalHeater/operationMode` | Yes | Yes | 5 min; staggered read-back after change |
| Primary auxiliary-heater type (disabled) | Diagnostic sensor | `/heatSources/additionalHeater/primary/type` | No | No | startup only |
| Emergency mode | Sensor | `/heatSources/currentEmergencyMode` | No | No | 60 s |
| System supply temperature, with a heat pump *System supply temperature (T0)* (before 0.9.1 *Supply temperature*) | Sensor | `/heatSources/actualSupplyTemperature` | No | No | 60 s |
| Energy management status | Sensor | `/heatSources/emStatus` | No | No | 60 s |
| Heat source active (before 0.9.1 *Burner status*; also exists on boilers) | Sensor; on a heat pump created disabled from 0.9.0 (see [default activation](#maturity-and-default-activation)) | `/heatSources/flameStatus` | No | No | 60 s |
| Return temperature | Sensor | `/heatSources/returnTemperature` | No | No | 60 s |
| Passive-cooling inlet temperature | Sensor | `/heatSources/passiveCooling/inflowTemp` | No | No | 60 s |
| PV contact status | Sensor | `/heatSources/pvContactState` | No | No | 60 s |
| Smart Function active | Sensor or binary sensor | `/heatSources/smartFunction/active` | No | No | 60 s |
| Smart Function enabled (disabled); switch **Automatic absence** since 0.9.3-beta.7 (configuration; enabled by default since 0.9.3-beta.8) | Diagnostic sensor or binary sensor, and switch | `/heatSources/smartFunction/enabled` | Capability-dependent | Yes, only as text `on`/`off` with write permission (expected, untested) | 5 min; read back after change |
| Standby mode | Sensor | `/heatSources/standbyMode` | No | No | 60 s |
| System pressure | Sensor | `/heatSources/systemPressure` | No | No | 60 s |
| System pressure status (calculated) | Derived status sensor | System pressure and `/heatSources/systemPressureRange` | No | No | with system pressure |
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
| Heating limit outdoor temperature (central, number since 0.9.2-beta.3; before 0.9.3-beta.7 *Stop heating at outdoor temperature*) | Number control (enabled by default since 0.9.3-beta.8), only with limits | `/system/seasonOptimizer/heatingThreshold` | Yes where reported | Yes (expected, untested) | 5 min; read back after change |
| Cooling start outdoor temperature (central, number since 0.9.2-beta.3; before 0.9.3-beta.7 *Start cooling at outdoor temperature*) | Number control (enabled by default since 0.9.3-beta.8), only when the path is found | `/system/seasonOptimizer/coolingThreshold` | Yes where reported | Yes (expected, untested) | 5 min; read back after change |
| Current heating/cooling status (disabled) | Diagnostic sensor | `/system/globalSeasonOptimizer/currentMode` | No | No | 60 s |
| iSRC support (disabled) | Diagnostic sensor | `/system/iSRC/supportStatus` | No | No | startup only |
| Outdoor temperature source | Diagnostic sensor | `/system/sensors/temperatures/outdoorTemperatureSource` | No | No | 15 min |
| Outdoor temperature | Sensor | `/system/sensors/temperatures/outdoor_t1` | No | No | 15 min |
| Maintenance request, First maintenance request, Locking fault (since 0.9.3-beta.8 named and enabled; before generic disabled readings; a room controller shows its own maintenance entities instead) | Diagnostic sensor; the maintenance request and the locking fault on or off, the first maintenance request as reported | `/system/appliance/maintenanceRequest`, `/system/appliance/firstMaintenanceRequest`, `/system/appliance/lockingError` | No | No | 15 min |
| System type | Diagnostic sensor; states `heatpump_single`, `heatpump_cascade`, `boiler_single`, `hybrid` (also for `hybman` and `hybridBoiler`) and, since 0.9.3-beta.8, `ehybrid` for `eHybrid`, a heat pump with an additional heater (before shown as `hybrid`) | `/system/type` | No | No | startup only |
| Variable tariff – support (before 0.9.1 *Support status*) | Diagnostic sensor | `/system/variableTariff/supportStatus` | No | No | startup only |
| Variable tariff active (iCom, disabled, since 0.9.2) | Diagnostic binary sensor | `/application/tbso/enable` | Yes | No | 1 h (since 0.9.3-beta.7; before startup only) |
| SmartGrid optimised hour (iCom heat pump, disabled, since 0.9.3-beta.7) | Diagnostic binary sensor, attribute `optimised_hours` | Tariff service `/gservice_tariff/relativePrice/{tariff}` | Yes | No | once a day; after a failure 1 h |
| Tariff ID (iCom, disabled, since 0.9.2) | Diagnostic sensor, attribute `tariff_selected` (0 = no tariff chosen) | `/application/tbso/electricity/tariffID` | Yes | No | 1 h (since 0.9.3-beta.7; before startup only) |

**Switches and area actions:** Home Assistant takes every entity without a
category along when you call an action on an area, a floor or a device (for
example a scene "everything off"). To keep such calls from starting the away
or holiday mode, the switches **Away mode**, the hot water **Holiday mode**
(`/system/holidayMode`), the water softener **Holiday mode** and **Reduce
temperature on alarm** are configuration entities since 0.9.3. Their unique
ID, entity ID, name and enabled state do not change; an existing entity takes
the category when the integration loads. **Extra hot water** and **Pool**
stay as they were, so an area action can still start an extra charge or the
pool heating; a scene should list the entities it means, or exclude these two.

*Deutsch:* Home Assistant nimmt bei Aktionen auf einen Bereich, eine Etage
oder ein Gerät alle Entitäten ohne Kategorie mit (etwa eine Szene „alles
aus“). Damit solche Aufrufe nicht Abwesenheit oder Urlaub starten, sind die
Schalter **Abwesenheitsmodus**, **Urlaubsmodus** (Warmwasser und
Wasserenthärter) und **Temperaturabsenkung bei Störung** seit 0.9.3
Konfigurationsentitäten. Unique-ID, Entity-ID, Name und Aktivierung bleiben;
eine vorhandene Entität übernimmt die Kategorie beim Laden. **Extra-Warmwasser**
und **Pool** bleiben unverändert: Eine Bereichsaktion kann also weiterhin eine
Zusatzladung oder die Poolheizung starten; eine Szene sollte die gemeinten
Entitäten nennen oder diese beiden ausnehmen.

**Automatic absence (smart function, since 0.9.3-beta.7):** on a ConnectKey
system that reports `/heatSources/smartFunction/enabled` as writable text
with exactly `on` and `off` (or without a list and a current `on` or
`off`), the switch **Automatic absence** turns it on or off. It is a
configuration entity, enabled by default since 0.9.3-beta.8; a change reads
the value first, is sent once and read back. A boolean or another form keeps the reading only,
which stays as it was. *Expected, untested on a real installation.*

*Deutsch:* Meldet eine ConnectKey-Anlage `/heatSources/smartFunction/enabled`
als beschreibbaren Text mit genau `on` und `off` (oder ohne Liste mit dem
aktuellen Wert `on` oder `off`), schaltet der Schalter **Automatische
Abwesenheit** die Smart Function ein oder aus (seit 0.9.3-beta.7). Er ist
eine Konfigurationsentität, seit 0.9.3-beta.8 standardmäßig aktiviert; eine Änderung liest
den Wert zuerst, wird einmal gesendet und zurückgelesen. Ein boolescher Wert
oder eine andere Form bleibt nur lesbar, der Lesesensor bleibt unverändert.
*Erwartet, an keiner echten Anlage getestet.*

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
unknown value stays as reported. Since 0.9.0-alpha.2 the state values of these
entities are therefore different: automations and templates that check the
raw values need the new ones.

Since 0.9.3-beta.7 three more readings show translated states: the active heat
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
controller's Info menu shows it as *Vorlauftemperatur*. Up to 0.9.0 the
entity was called *Supply temperature* and, under the heat pump device, read
like the heat pump's flow; since 0.9.1 it is *System supply temperature*
(*Vorlauftemperatur Anlage*); in a plant with a heat pump its sensor code
*(T0)* is added from 0.9.3. Its entity ID, unique ID and history stay; a
name you set yourself stays as well. The supply temperature of a heating
circuit (`/heatingCircuits/{hc}/actualSupplyTemperature`) keeps its name.

Some K30/K40 gateways report the supply temperature of a heating circuit as
`/heatingCircuits/{hc}/actualSupplyTemp` and answer the usual
`actualSupplyTemperature` with "not found". Since 0.9.3-beta.7 both names give the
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
Since 0.9.0-alpha.2 the last two are read at startup only and the first two
with the long-term values (15 minutes, 30 minutes with the cloud-friendly
profile). Lists and containers
that only reveal new devices, zones, solar circuits or ventilation zones and
give no entity (for example `/devices/list` or `/zones/list`) are read hourly.
On a room controller the zone list is read every five minutes, because it
shows the open window and the standby of each zone.

### Heat generator models

Since 0.9.1 every gateway with a module list has one diagnostic sensor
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
interface) do not count as heat generators; since 0.9.3-beta.6 the
components among them appear in `components`.

The unique ID is `<gateway>:heat_generator`. It does not depend on the
position of a module, on the source or on the language, so the entity stays
the same with only the cloud, only the local access, both of them, after a
change between them and after a device exchange. The attribute keys below
are fixed English keys; their values are never translated.

| Attribute | Content |
|---|---|
| state | Product name of the main heat generator: the first module with the role `heat_source`, otherwise `boiler` (reserved, see below), otherwise the first module of the list; at most 255 characters without control characters. Without a module with a product name (since 0.9.3-beta.6): the name of the component at the heat generator's place (place 8), see `state_basis` below. `unknown` without either |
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
To find a table entry they are compared word by word (since
0.9.3-beta.7): a name is split at every character that is not a letter or a
digit, and case and word order do not matter, but every word must be there,
the number of a size included. `Logatherm WLW MB-5 AR` is therefore the
documented `WLW-5 MB AR`, while `WLW MB-7 AR` is another size and `WLW MB
AR` alone matches nothing. A product line name such as `Logatherm` or
`Compress` may stand in front of a name only where the table allows it.
Role, family, construction, power and brand family come only from the model
table `heat_generator_models.json` and stay `null` without a matching entry;
nothing is derived from parts of a name or from the position of a module in
the list. The role comes from the hardware type. Since 0.9.3-beta.7 the
monobloc outdoor units WLW-5/7/10/12 MB AR, the outdoor units AW 4/5/7 OR-S
and AW 10/12 OR-T and the outdoor units of the CS3800i AW and CS8800i AW
also get the role `outdoor_unit` from their product name, because the
manufacturer documents name them as outdoor units; such a unit is recognised
even when it reports no hardware type. Since 0.9.3-beta.6 a module
that the model table gives no role, for example one without a hardware type,
gets the role that the [component table](system-components.md) gives its
type number at its place, only from an entry with the basis `rule`,
`observed`, `documented` or `expected` (for example `outdoor_unit` for type 65281 at
place 8); the type number and place are not part of what a restart keeps,
the plant model's stored row gives them back. Every table entry names its
evidence: `observed` (seen in the module list of a real installation) or
`documented` (stated in a datasheet or on a product page of the
manufacturer; the entry keeps the address, and only the manufacturer sites
listed in the table are accepted). In 0.9.1 the table holds:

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

Since 0.9.3-beta.6 the sensor states the version of its interface in
`contract_version` (now `1`). Contract 1 keeps every key of 0.9.1 to
0.9.3-beta.5 with the same values and meaning and only adds keys. A sensor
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
  the state is `unknown` (since 0.9.3-beta.8 stated here; the sensor has always
  filled them so): a plant whose kind is known but that names no heat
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
| `heat_pump_type` | Since 0.9.3-beta.7: the heat pump type the heat sources report (`heatPumpType`): `air_water`, `exhaust_air_water` (an exhaust air heat pump), `brine_water` (a liquid source) or `water_water`; `null` without one or when two heat pumps report different types. `heat_source_type` stays as it is (`air` also for an exhaust air heat pump). Taken from the plant model's inputs, so a restart does not change it. Exhaust air heat pumps are tested with simulated data only |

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
the release notes and never installs: the entity has no install function, and
no request confirms an update or changes the gateway's automatic update
setting. Installing stays in the Bosch or Buderus app: an update interrupts
the gateway and the heating system for a while, can change what the local
access offers, and an install action in Home Assistant could be started by an
automation. The attributes are `auto_update_enabled` and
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
| Active schedule | Sensor; select only with two readable programs (since 0.9.0-alpha.6) | `/heatingCircuits/{hc}/activeSwitchProgram` | Yes | Yes, A/B and since 0.9.3-beta.7 every further value the gateway lists, such as `hp_optimized` ("No time program", expected, untested) | 5 min; read back after change |
| Control type (select since 0.9.4) | Sensor and select (disabled), not on room controllers | `/heatingCircuits/{hc}/controlType` | Yes | Yes, the advertised values except `ISRC` (expected, untested); see [heating controls](heating-controls.md#heating-curve-room-influence-and-control-type-of-a-circuit) | 5 min; read back after change |
| Desired temperature | Sensor | `/heatingCircuits/{hc}/currentRoomSetpoint` | No | No | 60 s |
| Current heating/cooling status | Sensor | `/heatingCircuits/{hc}/currentSuWiMode` | No | No | 60 s |
| Heating/cooling switching | Sensor | `/heatingCircuits/{hc}/suWiSwitchMode` | No | No | 60 s |
| Heating/cooling support | Sensor | `/heatingCircuits/{hc}/heatCoolMode` | No | No | 60 s |
| Heating system | Diagnostic sensor | `/heatingCircuits/{hc}/heatingType` | No | No | startup only |
| Dew point (calculated) | Derived temperature sensor | `roomtemperature` + `actualHumidity` | No | No | with both 60 s inputs |
| Manual setpoint | Sensor and number control | `/heatingCircuits/{hc}/manualRoomSetpoint` | Yes | Yes | 5 min; read back after change |
| Maximum supply temperature | Sensor (disabled) and number control (disabled) | `/heatingCircuits/{hc}/maxFlowTemp` | Yes | Yes; whole degrees (Celsius) | 5 min; staggered read-back after change |
| Target supply temperature (up to 0.9.3 a disabled reading without a name; only where the circuit reports it in °C) | Diagnostic sensor, °C | `/heatingCircuits/{hc}/targetSupplyTemp` | No | No | 60 s, with the heating supply setpoint (15 min up to 0.9.3); 5 min where the cloud reports both as writable |
| Heating supply setpoint (as above; expected, untested on a real installation) | Diagnostic sensor, °C | `/heatingCircuits/{hc}/heatingFlowSetpoint` | No | No | 60 s; 5 min where the cloud reports it as writable |
| Name (only when configured) | Diagnostic sensor | `/heatingCircuits/{hc}/name` | Yes | No | 5 min (15 min while all its entities are disabled; startup only before 0.9.3-beta.8); startup only when reported read-only |
| Circuit name | Text control (disabled), since 0.9.3-beta.7 | `/heatingCircuits/{hc}/name` | Only on K30/K40 with a known `valueConfig` coding | Yes (expected, untested) | 5 min (15 min while all its entities are disabled; startup only before 0.9.3-beta.8); read back after change |
| Operation mode | Sensor and select | `/heatingCircuits/{hc}/operationMode` | Yes | Yes | 5 min; staggered read-back after change |
| Operating status | Sensor | `/heatingCircuits/{hc}/overallStatus` | No | No | 60 s |
| Schedule type | Sensor | `/heatingCircuits/{hc}/switchProgramMode` | Yes | Since 0.9.3-beta.7 in the schedule dialog after a confirmation (expected, untested) | 5 min |
| Schedule name A | Sensor | `/heatingCircuits/{hc}/switchPrograms/nameA` | Yes | No | 5 min |
| Time program A (B) | Diagnostic enum sensor; a program with temperatures (`absolute`) is a temperature sensor | `/heatingCircuits/{hc}/switchPrograms/A` | Yes; since 0.9.2-beta.2 enabled when the gateway reports it writable (first registration only) | Yes, under Configure (since 0.9.0-alpha.6) and with the action `set_switch_points` | 15/30 min; scheduled level recalculated locally each minute; read back after change |
| Time program name A (B) | Text control (enabled by default since 0.9.3-beta.8) | `/heatingCircuits/{hc}/switchPrograms/nameA` | Only with a known `valueConfig` coding, not on iCom | Yes (expected, untested) | 5 min; read back after change |
| Cooling time program | Diagnostic enum sensor (`on`/`off`) | `/heatingCircuits/{hc}/cooling/switchPrograms/A` | Yes when writable | Yes, when limits and the cooling level `on` are reported (expected, untested) | 15/30 min |
| Heating temperature (sensor before 0.9.1 *Heating*) | Sensor and number control | `/heatingCircuits/{hc}/temperatureLevels/comfort2` | Yes | Yes | 5 min; read back after change |
| Setback temperature (sensor before 0.9.1 *Reduced*) | Sensor and number control | `/heatingCircuits/{hc}/temperatureLevels/eco` | Yes | Yes | 5 min; read back after change |
| Summer/winter switching (select since 0.9.2) | Sensor (disabled) and select | `/heatingCircuits/{hc}/suWiSwitchMode` | Yes | Yes, not on room controllers (expected, untested) | 5 min; read back after change |
| Heating limit outdoor temperature (number since 0.9.2; before 0.9.3-beta.7 *Stop heating at outdoor temperature*) | Sensor (disabled) and number control | `/heatingCircuits/{hc}/suWiThreshold` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Cooling: room setpoint (number since 0.9.2) | Sensor and number control (enabled by default since 0.9.3-beta.8) | `/heatingCircuits/{hc}/cooling/roomTempSetpoint` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Cooling: outdoor temperature limit (number since 0.9.2; before 0.9.3-beta.7 *Start cooling at outdoor temperature*) | Sensor (disabled) and number control (enabled by default since 0.9.3-beta.8), only while cooling is offered | `/heatingCircuits/{hc}/cooling/outdoorThreshold` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Away temperature (number since 0.9.2) | Sensor (disabled) and number control | `/heatingCircuits/{hc}/awayTemperature` or `.../temperatureLevels/awayTemperature` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Cooling temperature (number since 0.9.2) | Sensor (disabled) and number control (enabled by default since 0.9.3-beta.8) | `/heatingCircuits/{hc}/cooling/temperatureLevels/on` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Boost (switch since 0.9.2-beta.3) | Sensor (disabled) and switch (enabled by default since 0.9.3-beta.8; also the preset *Boost* of the thermostat), only with exactly the values `on` and `off` advertised, not on room controllers | `/heatingCircuits/{hc}/boostMode` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Boost duration (number since 0.9.2-beta.3) | Sensor (disabled) and number control (enabled by default since 0.9.3-beta.8), only with limits | `/heatingCircuits/{hc}/boostDuration` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Boost temperature (number since 0.9.2-beta.3) | Sensor (disabled) and number control (enabled by default since 0.9.3-beta.8), only with limits | `/heatingCircuits/{hc}/boostTemperature` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Cooling: operation mode (select since 0.9.2-beta.3; before, the name read as a second operating mode) | Sensor and select (enabled by default since 0.9.3-beta.8), only with the advertised modes `off`, `manual`, `auto` | `/heatingCircuits/{hc}/cooling/operationMode` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Cooling: control type (renamed in 0.9.2-beta.3) | Sensor (disabled) | `/heatingCircuits/{hc}/cooling/controlType` | Yes | No | 5 min |
| Setpoint optimization (switch since 0.9.2-beta.3) | Sensor (disabled) and switch (enabled by default since 0.9.3-beta.8), not on room controllers | `/heatingCircuits/{hc}/setpointOptimization` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Open window detection (switch since 0.9.2-beta.3) | Switch (disabled), only when the path is found, not on room controllers | `/heatingCircuits/{hc}/openWindowDetection/enabled` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Cooling start outdoor temperature (circuit, number since 0.9.2-beta.3; before 0.9.3-beta.7 *Start cooling at outdoor temperature*) | Number control (disabled), only when the path is found | `/heatingCircuits/{hc}/suWiCoolingThreshold` | Yes | Yes (expected, untested) | 5 min; read back after change |
| Heating curve base point (number since 0.9.4) | Sensor (disabled) and number control, only when writable with limits, not on room controllers | `/heatingCircuits/{hc}/heatCurveMin` | Yes (iCom) | Yes, never above the end point (expected, untested) | 5 min; read back after change |
| Heating curve end point (number since 0.9.4) | Sensor (disabled) and number control, only when writable with limits, not on room controllers | `/heatingCircuits/{hc}/heatCurveMax` | Yes (iCom) | Yes, never below the base point (expected, untested) | 5 min; read back after change |
| Room influence (number since 0.9.4) | Sensor (disabled) and number control (K), only when writable with limits, not on room controllers | `/heatingCircuits/{hc}/roomInfluence` | Yes (iCom) | Yes (expected, untested) | 5 min; read back after change |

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
current local time. Since 0.9.2-beta.2 a sensor is enabled when the gateway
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

Since 0.9.3-beta.7 the extra hot-water duration uses full hours where the system's
shortest duration is 60 minutes or more (the K40: 60 to 2,880 minutes) and on
systems with an HMI800 HP Light (component type 240 in `/system/info`): the
control runs from the first to the last full hour within the reported limits
in steps of 60 minutes, and another value is refused before anything is sent,
also in **Operate appliance**. Other systems keep 15-minute steps. A reading
off the full hours stays shown as it is.

On a combination boiler (the kind the water heater shows: `dhwType` `COMBI`
in any letter case since 0.9.3-beta.8, before exactly `COMBI`) that reports a writable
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
| Actual hot-water temperature | Sensor | `/dhwCircuits/{dhw}/actualTemp` | No | No | 60 s |
| Extra hot water | Sensor and switch | `/dhwCircuits/{dhw}/charge` | Yes | Yes | 5 min; read back after change |
| Extra hot-water duration | Sensor and number control | `/dhwCircuits/{dhw}/chargeDuration` | Yes | Yes; steps of 15 minutes, full hours from a 60-minute minimum or with an HMI800 HP Light | 5 min; read back after change |
| Extra hot-water remaining time | Sensor | `/dhwCircuits/{dhw}/chargeRemainingTime` | No | No | 60 s |
| Current setpoint | Sensor; temperature shown by the water heater | `/dhwCircuits/{dhw}/currentSetpoint` | No (on every known gateway) | Only where reported writable: through the water heater and a reset button, disabled by default (expected, untested) | 60 s |
| Current temperature level | Sensor | `/dhwCircuits/{dhw}/currentTemperatureLevel` | No | No | 60 s |
| Name | Diagnostic sensor | `/dhwCircuits/{dhw}/name` | Yes | No | 5 min (15 min while all its entities are disabled; startup only before 0.9.3-beta.8); startup only when reported read-only |
| Circuit name | Text control (disabled), since 0.9.3-beta.7 | `/dhwCircuits/{dhw}/name` | Only on K30/K40 with a known `valueConfig` coding | Yes (expected, untested) | 5 min (15 min while all its entities are disabled; startup only before 0.9.3-beta.8); read back after change |
| Active schedule | Sensor (disabled) and select (enabled by default since 0.9.3-beta.8), since 0.9.3-beta.7 | `/dhwCircuits/{dhw}/activeSwitchProgram` | Where reported (iCom: asked once per circuit) | Yes, A/B (expected, untested) | 5 min; read back after change |
| Operation mode | Sensor and select | `/dhwCircuits/{dhw}/operationMode` | Yes | Yes | 5 min; read back after change |
| Operating status | Sensor | `/dhwCircuits/{dhw}/overallStatus` | No | No | 60 s |
| Reduce temperature on alarm | Sensor and switch | `/dhwCircuits/{dhw}/reduceTempOnAlarm` | Yes | Yes | 5 min; read back after change |
| Extra hot-water setpoint | Sensor and number control | `/dhwCircuits/{dhw}/singleChargeSetpoint` | Yes | Yes | 5 min; read back after change |
| Thermal disinfection | Sensor | `/dhwCircuits/{dhw}/tdMode` | No | No | 60 s |
| Start threshold Eco+ | Sensor and number control | `/dhwCircuits/{dhw}/temperatureLevels/eco` | Yes | Yes | 5 min; read back after change |
| Start threshold Comfort | Sensor and number control | `/dhwCircuits/{dhw}/temperatureLevels/high` | Yes | Yes | 5 min; read back after change |
| Start threshold Eco | Sensor and number control | `/dhwCircuits/{dhw}/temperatureLevels/low` | Yes | Yes | 5 min; read back after change |
| Setpoint level off | Sensor | `/dhwCircuits/{dhw}/temperatureLevels/off` | No | No | 15 min |
| Time program A | Diagnostic enum sensor | `/dhwCircuits/{dhw}/switchPrograms/A` | Yes; since 0.9.2-beta.2 enabled when the gateway reports it writable (first registration only) | Yes, under Configure (since 0.9.0-alpha.6) and with the action `set_switch_points` | 15/30 min; scheduled level recalculated locally each minute; read back after change |
| Hot water time program (WDDW2) | Diagnostic temperature sensor (`off` → no value, attribute `scheduled: off`) | `/dhwCircuits/dhw1/switchPrograms/program1` | Yes when writable | Yes, with limits and the `manualSetpoint` range (expected, untested) | 15/30 min |
| Heating / cooling time program (zone) | Diagnostic temperature sensors | `/zones/{zone}/switchPrograms/heating`, `.../cooling` | Yes when writable | Yes, with limits, range and step (expected, untested) | 15/30 min |
| Ventilation time program | Diagnostic enum sensor | `/ventilation/zone1/switchPrograms/cp` | Yes when writable | Yes, with the levels listed in `ventilationLevels` (expected, untested) | 15/30 min |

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
value; since 0.9.3-beta.8 a value within the limits stays within them, so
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
available. Since 0.9.1 they are named *Start threshold Eco+*, *Start
threshold Eco* and *Start threshold Comfort* (before *… start temperature*);
the sensor of the `off` level is *Setpoint level off* (before *Off*), the
value set for that level (0 °C on a WLW176i heat pump). On that heat pump the Eco+ start
temperature is the lowest (40 °C), Eco and Comfort follow (51 °C and
53 °C). Home Assistant drops the "+" when it builds an entity ID, so the
Eco+ and the Eco start temperature get the same base ID: one ends in
`…_eco_start_temperature`, the other in `…_eco_start_temperature_2`. On that
installation the first one is Eco+ and the second one Eco. The names always
show the right level; if in doubt, the unique ID ends in
`temperatureLevels:eco` (Eco+) or `temperatureLevels:low` (Eco).

Since 0.9.3-beta.7 the hot water entity has a temperature control that changes the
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
| Heat-pump type | Diagnostic sensor; states `air_water`, `brine_water` (a liquid source), `exhaust_air_water` and `water_water`, the names of the attribute `heat_pump_type` of the heat generator sensor (since 0.9.3-beta.8; before an exhaust air heat pump showed `exhaust_air` and a water/water heat pump its raw value) | `/heatSources/{hs}/heatPumpType` | No | No | startup only |
| Current power | Sensor | `/heatSources/{hs}/actualPower` | No | No | 60 s |
| Current power percentage | Sensor | `/heatSources/{hs}/powerPercentage` | No | No | 60 s |
| Defrost active | Binary sensor or status sensor | `/heatSources/{hs}/defrostActive` | No | No | 60 s |
| Brine outlet temperature | Sensor | `/heatSources/{hs}/brineCircuit/collectorInflowTemp` | No | No | 60 s |
| Brine inlet temperature | Sensor | `/heatSources/{hs}/brineCircuit/collectorOutflowTemp` | No | No | 60 s |
| Total starts | Diagnostic sensor | `/heatSources/{hs}/numberOfStarts` → `total` | No | No | 15 min |
| Heating starts | Diagnostic sensor | `/heatSources/{hs}/numberOfStarts` → `ch` | No | No | 15 min |
| Cooling starts | Diagnostic sensor | `/heatSources/{hs}/numberOfStarts` → `cooling` | No | No | 15 min |
| Hot-water starts | Diagnostic sensor | `/heatSources/{hs}/numberOfStarts` → `dhw` | No | No | 15 min |
| Pool-heating starts | Diagnostic sensor | `/heatSources/{hs}/numberOfStarts` → `pool` | No | No | 15 min |
| Condenser outlet temperature (TC3) | Diagnostic sensor | `/heatSources/{hs}/supplyFlowCondenserTemp` | No | No | 60 s |
| Heat source type (before 0.9.1 *System type*) | Diagnostic sensor; also `/heatSources/type` of a room controller, whose `Hybrid_Gas`, `Hybrid_Oil` and `No_Applicance` show as `hybrid_gas`, `hybrid_oil` and `no_appliance` since 0.9.3-beta.8 (before as reported) | `/heatSources/{hs}/type` | No | No | startup only |
| Total operating time | Diagnostic sensor | `/heatSources/{hs}/workingTime` → `total` | No | No | 15 min |
| Heating operating time | Diagnostic sensor | `/heatSources/{hs}/workingTime` → `ch` | No | No | 15 min |
| Cooling operating time | Diagnostic sensor | `/heatSources/{hs}/workingTime` → `cooling` | No | No | 15 min |
| Hot-water operating time | Diagnostic sensor | `/heatSources/{hs}/workingTime` → `dhw` | No | No | 15 min |

Start-counter entities are registered even when the discovered resource has an
empty or partial startup payload. Pool-heating starts are always created, but
disabled by default, because not every system heats a pool; enable them if
yours does. From 0.9.0, other parts missing from the reading they are first
created from, such as cooling starts on a gas boiler, are created disabled
as well; existing entities keep their setting. They are named **Anzahl der Starts Poolheizung** in German and **Number of
starts Pool heating** in English. Find them under **Settings → Devices &
services → Entities**, filtered by this integration. The value stays unknown
until the gateway supplies `pool`. It uses the existing 15-minute request,
with no additional polling.

The total starts and the total system run time of all heat sources
(`/heatSources/numberOfStarts`, `/heatSources/workingTime/totalSystem`) are
created disabled from 0.9.0 when the system reports exactly one heat source:
they then show the same values as its total starts and total operating time.
With a cascade or a hybrid system they stay enabled. Existing entities keep
their setting.

The brine names use the heating-system perspective: `collectorInflowTemp` is
the fluid leaving the heat pump for the ground collector, while
`collectorOutflowTemp` is the fluid returning to the heat pump. Per-source
paths are probed only for IDs actually reported below `/heatSources`.

## Readings only the local access provides

Every reading the local access offers becomes an entity. Readings that are not
needed in everyday operation are only disabled by default, never left out:
other systems may report values where the confirmed installation shows none.
Identifiers, addresses, network and privacy data are never entities, nor are
structures without a single value that feed other features (for example the
zone configuration or the device lists).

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
Otherwise, and for a path the cloud starts offering while Home Assistant runs,
the local-only entity is removed as before. For this comparison a local-only
sensor keeps the native unit of its last reading in its entity settings; the
entry drops it when the cloud's sensor continues it. After the local access is removed, the entities are
unavailable and are removed at the next reload or restart; adding the access
again before that keeps their settings. They belong to the system's cloud
access: while that access is stopped (for example waiting for a new sign-in),
they are not provided either, except while the system's entities come from the
stored inventory or from its local readings alone (see
[when the cloud stops](source-selection.md#when-the-cloud-stops)).

| Enabled | Readings |
| --- | --- |
| yes | current supply setpoint, primary flow rate (L/h), compressor and electric heater power (W), refrigerant circuit status, heating circuit pump, thermal disinfection running, silent mode, utility power block; since 0.9.0-alpha.6 also outdoor unit fan (PL3) and primary heating pump (PC0) speed (%), primary supply temperature (TC1), air intake temperature (TL2), hot gas (TR6), liquid line heating (TR3), high-pressure (JR1), low-pressure (JR0) and suction line (TR5) temperatures |
| no | cylinder temperature (the same value as the hot water temperature), liquid line cooling (TR4) and compressor temperatures; compressor speed (%, practically the same value as the enabled compressor modulation); a second compressor power reading and a coarse electric heater power; ventilation readings: exhaust, extract, outdoor and supply air temperatures, indoor, outdoor and highest humidity (%), indoor, outdoor and highest air quality (ppm, no device class), exhaust and supply fan power, summer bypass flap and auxiliary heater power (%), exhaust fan speed (rpm), supply fan speed (no device class or statistics), run time (min, from 0.9.0 with long-term statistics) and filter remaining time (min, no statistics) and the exhaust fan level; since 0.9.3-beta.7 which parts a power limitation affects (`/system/powerConstraints/affectedDomain/…`): the auxiliary heater for heating, for the hot water tank and for the primary circuit, and the refrigerant circuit, since 0.9.3-beta.8 also heating, cooling, hot water and pool, each a state (electrical power limitation, power guard, peak shaving; any other state the controller reports is shown as reported, camel case words joined with `_`). The meaning of the states is expected, untested on a real installation. Since 0.9.3-beta.8 also every other power constraint state the controller reports (`/system/powerConstraints/…/status`): hot water reduction on alarm, the auxiliary heater, cooling, hot water and heating blocks, the power limit and the PV input of the external inputs, the source temperature stops for heating and cooling (too high, too low), maintenance mode, electrical power target, electrical power limitation, power guard and the auxiliary heater block by the user, each active or inactive (expected, untested on a real installation) |
| no, diagnostic | the controller's other internal signals (`/signals/…`) with numeric readings: unit taken from the reading, long-term statistics when that unit is one of a measurement (not for run and remaining times), meaning not documented in detail. Identifiers, addresses or keys (for example the energy-management link ID) and free text are never offered. |

The readings enabled in 0.9.0-alpha.6 are what a hydraulic view of the
heat pump shows: its flow (TC1) and return, the source air (TL2), the fan and
pump speeds and the refrigerant circuit. On an existing installation they are
enabled at the next start, unless you disabled them yourself. Their entity
IDs stay as they were; TC1 and TL2 keep the IDs of their former names, for
example `…_additional_heater_flow_temperature` and
`…_evaporator_temperature`.

The controller's signals are offered as follows. Signals reported as true or
false, also as declared TRUE/FALSE states, are on/off states (`on`/`off`, not
`true`/`false`, since 0.9.0-alpha.2); compressor, electric heater stages 1 to 3,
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
(`SRC.IntDHW.HeatUpActive`) is an on/off state from 0.9.0, disabled: the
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
the flow rate (PC1) of heating circuit 1 are enabled. From 0.9.0 the compressor run times have
long-term statistics as a growing total, like the cloud's operating times;
the statistics start with the update, earlier values stay in the history
only. The compressor start delay is disabled. Eleven signals that are a
second source of a reading another entity already shows are named after it
with "(signal)", for example *Compressor speed (signal)*, *Return temperature
(TC0, signal)* or, from 0.9.0, *Cylinder temperature (TW1, signal)* and *Outdoor
temperature (signal)*; they are disabled diagnostic entities with long-term
statistics where their unit is one of a measurement. The relay of the hot
water 3-way valve shows the valve position like VW1 (*Heating* or *Hot
water*). An
**Installation date** sensor is derived from the three installation date
signals (year counted from 2000); the parts stay available, disabled. From
0.9.1 a date in the future or one that does not exist (the placeholder year
60 of a controller that was never given a date is 2060) shows as unknown. External
inputs and the room controller assignment are disabled states.

From 0.9.1 a signal reported in a pressure unit (`mbar`, `hPa`, `kPa` or
`Pa`, for example a pressure difference) shows its value with that unit as a
pressure, like one in `bar`. The value is shown as reported and never
converted; another spelling still shows the number without a unit. This is tested with synthetic
answers only and not verified on a real
system.

From 0.9.1 three gateway states have texts in every language: the EEBus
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
measuring range") and, since 0.9.2, `reported_state: low_flow` (the state
the device reported instead of a value), so such a flow can be told apart
from a missing reading; a measured flow has no such attribute, and a
measured 0 stays 0. A volume flow read through the cloud access is treated
the same way when its reading declares the low-flow state: "unknown"
instead of 65535, with the same attributes.

Since 0.9.3-beta.7 a setpoint that the controller reports as its declared
"off" value (an entry `off` in its state list) shows "unknown" with the
attribute `reported_state: off` instead of the value, for sensors and
numbers alike; see [heating controls](heating-controls.md#a-setpoint-reported-as-off).

Since 0.9.2 two diagnostic binary sensors show the same as on/off, so the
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
show the value the controller reports, 0 included. Up to 0.9.1 they showed
"unknown" while the energy management status reported "not connected";
since 0.9.2 a reported 0 is shown as 0. On a real installation without an
energy manager both report 0 all the time, which most likely means that no
energy manager asks for a supply temperature.

When an existing entity of a signal gets its reviewed form, it keeps its
unique ID and entity ID; its device class, unit or state class may change. A
run time that was shown in seconds keeps that unit (choose hours in the entity
settings if you like); new ones start in hours.

The signal formerly named "Compressor power" is called "Heat output
(compressor)" since 0.9.0-alpha.2 and "Heat output (thermal)" since 0.9.1: its
value matches the heat meter, so it is the thermal heat output, not the
electric power. Its entity ID stays; a name you set yourself stays as well.

From 0.9.0 the names follow the wording of the controller's Info menu (MX400)
more closely. Entity IDs, unique IDs and names you set yourself stay; only an
entity without a name of your own shows the new name:

- German: *Kompressor* instead of *Verdichter* in every name, as on the
  controller (for example *Kompressorlaufzeit Heizen*), and *HK1* for heating
  circuit 1 in the names of signals (*Volumenstrom HK1 (PC1)*).
- English: *Drip pan temperature (TA4)* (before *Drain pan temperature*),
  like the *Drip pan heater (EA0)*; *Flow rate HC1 (PC1)* and *Heating circuit pump
  HC1 (PC1)* (before *Heating circuit 1 …*); the hybrid manager's *4-way
  valve* (before *Four-way valve*).
- *Primary flow rate (PC0)* / *Volumenstrom primär (PC0)* (before *Volume flow* /
  *Volumenstrom*) for the flow of the heat source (`…/pumpVolumeFlow`), which
  its second source *Primary flow rate (PC0, signal)* repeats.
- The season signal `SC.SeasonOpt.Mode` is *Current heating/cooling status
  (signal)* (before *Season mode*): it repeats the cloud's current
  heating/cooling status.
- The hot water heat-up, the cylinder temperature and the outdoor
  temperature signals got names instead of *Signal SRC.…*.

From 0.9.3-beta.7 the signals of heating circuit 1 are named in the group of
the circuit, like its other entities: *Heating circuit 1 – Flow rate (PC1)*
instead of *System – Flow rate HC1 (PC1)* (German *Heizkreis 1 – Volumenstrom
(PC1)*), and the same for its pump, pump request, pump speed, supply setpoint,
requested and maximum supply temperature, current room setpoint and holiday
mode. The pump designation (PC1) and the note *(signal)* stay: they tell the
pump on the plant and the second source of a reading apart. Signals without a
reviewed meaning keep their signal path (for example *Signal
SC.HC1.FPD.Active*). Since 0.9.3-beta.8 the entity IDs follow these names
(see [Entity IDs follow the names](#entity-ids-follow-the-names)); names you
set yourself stay.

Since 0.9.1 two refrigerant circuit names say what the sensors measure,
also where the controller's wording differs. The Info menu calls TR3 and
TR4 *Verflüssigertemp. Heizung* and *Verflüssigertemp. Kühlung*; the API
documentation calls them liquid pipe temperatures, and that is what they
read. The condensing temperature is the high-pressure temperature (JR1), the
evaporating temperature the low-pressure temperature (JR0).

- *Liquid line temperature heating (TR3)* / *Temperatur Flüssigkeitsleitung
  Heizen (TR3)* (before *Condenser temperature heating (TR3)* /
  *Verflüssigertemperatur Heizen (TR3)*): the liquid refrigerant behind the
  water-side heat exchanger while heating. On a real heat pump it reads a little
  below JR1 and the condenser outlet water temperature (TC3).
- *Liquid line temperature cooling (TR4)* / *Temperatur Flüssigkeitsleitung
  Kühlen (TR4)* (before *Condenser temperature cooling (TR4)* /
  *Verflüssigertemperatur Kühlen (TR4)*): the liquid line of the cooling
  mode. While heating, the sensor sits at the evaporator inlet; on a heat
  pump that does not cool, it then reads about the low-pressure
  temperature (JR0), below the air intake temperature (TL2).
- The system supply temperature, see [Gateway and system](#gateway-and-system).

Entity IDs (`…_liquid_line_heating`, `…_liquid_line_cooling`), unique IDs,
the default activation (TR3 enabled, TR4 disabled) and names you set yourself
stay.

Further names of 0.9.1, again only for entities without a name of your own;
entity IDs, unique IDs and the activation of existing entities stay:

- *Heat source active* / *Wärmeerzeuger aktiv* (before *Burner status*): the
  reading (`flameStatus`) exists on boilers and heat pumps, so the name says
  neither burner nor compressor.
- *Heating temperature* and *Setback temperature* for the heating circuit
  sensors, as the number controls are named.
- *Heat output (thermal)* / *Heizleistung (thermisch)* (before *Heat output
  (compressor)*), and *Receiver valve (VR0)* / *Sammlerventil (VR0)* (before
  *Expansion valve VR0*; the reading is the signal `ReceiverValveActual`).
- *Silent mode* / *Flüstermodus* is the one term for the setting, its state
  and the signal (*Silent mode active (signal)*); *Season switching* /
  *Saisonumschaltung* for the select and the sensor. The two copies of the
  compressor state are *Compressor running (display signal)* and
  *Compressor running (heat pump signal)*.
- *Gateway ID* (before *Gateway UUID*), *Software family* (before *Sw
  Prefix*), *Variable tariff – support* (before *Support status*), *iSRC
  installation status* (before *Installation status*) and *Heat source type*
  next to *System type*.
- Controller signals whose meaning follows from their path and the recorded
  values have names instead of *Signal SRC.…*: the EEBus status and
  commissioning status, the external blocks of the auxiliary heater, heating,
  hot water and compressor, the maximum compressor speed, the buzzer, the
  controller operating time, the relays of the fan and the gas valves, the
  brine temperature and collector pressure switch flags, the compressor
  starts for cooling, the maximum supply temperature, the current room
  setpoint and the holiday mode of heating circuit 1, the modulation of
  the primary heating pump (PC0) and the eight holiday slots. They stay
  generic, disabled diagnostic entities. Signals whose meaning was open, for
  example the four *PermittedAirTemp/Temp* flags that report on/off for a
  temperature name, kept the signal path (two of them are named since
  0.9.2, see below).

Since 0.9.2 more controller signals have names instead of *Signal …*, again
only for entities without a name of your own. They stay generic, disabled
diagnostic entities; entity IDs, unique IDs and the activation of existing
entities stay. The names follow the manufacturer's manuals, the state names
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
next to `ch`, `dhw` and none. Since 0.9.2 it is shown as *Frost range*
instead of *Frost protection*: on a real installation the heat pump reported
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
software version** since 0.9.2. It reads the module lists the integration
already reads (the cloud's system information, the local system
information), takes only a module whose role is `outdoor_unit` (from the
heat generator model table, or since 0.9.3-beta.6 from its type number at its
place, see [heat generator models](#heat-generator-models); since
0.9.3-beta.7 the product name of a documented outdoor unit (WLW MB AR,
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

The names of the readings in the sections above that are created disabled
for new installations (the total starts and total run time of a single heat
source, the pool starts, the installation date parts, the gas valve relays,
the software update details and the permitted pressure limits) were already
disabled in 0.9.0; 0.9.1 only tests it.

Hybrid systems with an HM200 hybrid manager report additional readings of the
outdoor unit and the hybrid manager through the local access: temperatures of
the outdoor unit, heat pump supply and return, compressor and pump speeds,
valve position, compressor timers and run times, the smart grid mode (not
used, blocked, normal, preferred, forced; without a state list the numbers 0
to 4 in this order, as the controller declares them, not verified) and on/off
states such as defrosting or the 4-way valve. They are disabled by default and have not been verified on a
real system. The unit and states the gateway reports take precedence; a
reading that is either a temperature or an on/off state becomes one entity,
decided by its answer. From 0.9.0 their compressor run times have long-term
statistics, like the other cumulative local run times; a lower count after a
reset of the device starts a new cycle, never a negative run time. They are
shown on the existing heating device.

Whether a hybrid system reports its volume flows in the same steps as a heat
pump alone is not established. The volume flows are therefore shown as the
gateway reports them, never rescaled. From 0.9.1 the diagnostics tell when a
system is detected as a hybrid system and mark its volume flows as
unverified (see [diagnostics](diagnostics.md)). If you have a hybrid system,
compare the volume flow shown in Home Assistant with the display of the
device and report the result.

The refrigerant circuit status also shows the states the gateway itself
declares (for example off, hot water, pool and pool heating), so it no longer
reads "unknown" while the heat pump is idle. Other local states also accept
the values their gateway declares.

Compare a few values with the heat pump display before relying on them; the
meaning of the technical readings follows the official local API
documentation.

### Sensor codes in entity names

From 0.9.3 the names of the readings that have a sensor code on the controller
display end with that code in brackets, in every language: *Description
(Code)*. The German names stay close to the wording of the display (*Zuheizer
Stufe 1*, *Leistung Zuheizer*, *Kompressor-Istdrehzahl*). Only the names
changed; entity IDs and unique IDs are the same as before, and a name you set
yourself stays.

| Code | Reading | Name (English) |
| --- | --- | --- |
| T0 | System supply, behind a buffer cylinder the heating side's flow (`/heatSources/actualSupplyTemperature`); only in a plant with a heat pump | System supply temperature (T0) |
| TC1 | Flow of the heat pump itself | Primary supply temperature (TC1) |
| TC3 | Condenser outlet | Condenser outlet temperature (TC3) |
| TL2 | Air intake | Air intake temperature (TL2) |
| TW1 | Hot water cylinder sensor (local reading and its signal) | Cylinder temperature (TW1), Cylinder temperature (TW1, signal) |
| PC0 | Primary heating pump and its flow | Primary flow rate (PC0), Primary heating pump (PC0) |
| EA0 | Drip pan heater | Drip pan heater (EA0) |

The entity ID of the primary supply temperature still ends in
`…additional_heater_flow_temperature` although the reading is TC1, the flow of
the heat pump; the entity ID of the air intake temperature ends in
`…evaporator_temperature` although the reading is TL2. The IDs stay for
compatibility. The liquid line temperatures keep the codes TR3 and TR4.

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
names, entity IDs and the language do not matter. Since the card's release
0.19.0 ([pull request #408](https://github.com/Sturmi77/heatpump-hydraulic-card/pull/408))
the preset covers installations with only the cloud, with the cloud and a
local access, and with only a local access; earlier releases of the card
use only cloud entities. The
updated preset was compared live on a real installation while the heat pump was
heating, and with recorded states for defrost, hot water and standby. With
only a local access it is untested on a real installation.

- 0.9.1 only changed display names; the preset maps by unique ID, so
  nothing changes for it.
- Unique IDs, translation keys, states and units of the mapped entities are
  unchanged in 0.9.0.
- On a new installation with a single heat pump, the total starts
  (`heatSources:numberOfStarts`) and the total system run time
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

The refrigerant circuit temperatures for the details are enabled by default
since 0.9.0-alpha.6, also on installations from before, unless you disabled
them yourself. TC1 and TL2 keep the entity IDs of their former names
(`…_additional_heater_flow_temperature`, `…_evaporator_temperature`).

<!-- site:catalog-2 -->

## Energy counters

All values are cumulative energy in kWh, not instantaneous power.

| Entity | HA type | PointT resource / subvalue | PointT reports writable | Controllable in HA | Polling |
|---|---|---|:---:|:---:|---:|
| Heating – Heat produced | Sensor | `/heatSources/emon/chConsumption` → `outputProduced` | No | No | 5 min |
| Heating – Heat-pump electricity consumption | Sensor | `/heatSources/emon/chConsumption` → `compressor` | No | No | 5 min |
| Heating – Electric auxiliary-heater consumption | Sensor | `/heatSources/emon/chConsumption` → `eheater` | No | No | 5 min |
| Heating – Electricity consumption | Sensor | `/heatSources/emon/chConsumption` → `electricity`, otherwise `compressor + eheater` | No | No | 5 min |
| Cooling – Cooling energy produced | Sensor | `/heatSources/emon/coolingConsumption` → `outputProduced` | No | No | 5 min |
| Cooling – Heat-pump electricity consumption | Sensor | `/heatSources/emon/coolingConsumption` → `compressor` | No | No | 5 min |
| Hot water – Heat produced | Sensor | `/heatSources/emon/dhwConsumption` → `outputProduced` | No | No | 5 min |
| Hot water – Heat-pump electricity consumption | Sensor | `/heatSources/emon/dhwConsumption` → `compressor` | No | No | 5 min |
| Hot water – Electric auxiliary-heater consumption | Sensor | `/heatSources/emon/dhwConsumption` → `eheater` | No | No | 5 min |
| Hot water – Electricity consumption | Sensor | `/heatSources/emon/dhwConsumption` → `electricity`, otherwise `compressor + eheater` | No | No | 5 min |
| Total – Heat produced | Sensor | `/heatSources/emon/totalConsumption` → `outputProduced` | No | No | 5 min |
| Total – Heat-pump electricity consumption | Sensor | `/heatSources/emon/totalConsumption` → `compressor` | No | No | 5 min |
| Total – Electric auxiliary-heater consumption | Sensor | `/heatSources/emon/totalConsumption` → `eheater` | No | No | 5 min |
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
[Calculated values](calculated-values.md). Since 0.9.3-beta.8 the entity
exists on such a hybrid system also when the gateway's collection reports no
`compressor` and `eheater` parts at all (it counts the boiler's heat, burner
and auxiliary electricity, #138): it is created when the heat pump's own
collection of the same mode reports heat and electricity, enabled for the total
and disabled for heating and hot water as above, under the same unique ID.
*Deutsch:* Seit 0.9.3-beta.8 entsteht *Gesamt – Umweltenergie (berechnet)* bei
einer Hybridanlage auch dann, wenn die Sammlung des Gateways nur Wärme, Brenner
und Strom des Kessels meldet: aus Wärme minus Verdichter der Wärmepumpe
(`/heatSources/hs2/emon/...`), ohne Wert bei negativer Differenz. A user with a
heating and cooling heat pump confirmed on 0.9.2-beta.3 (discussion #111) that the heating
and hot water values equal the user's own calculation to the last digit and that the
total equals both plus the cooling energy.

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
coarse reading) and the *Electric auxiliary-heater consumption* counters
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
own under its heat source. Since 0.9.3-beta.8 these three entities are named
after the boiler, for example **Boiler – Total – Heat produced** (in German
*Kessel – Gesamt – Erzeugte Wärme*), and so are their period entities and
statistics (see [plant recordings](recordings.md#the-heat-pump-of-a-hybrid-system)).
Unique IDs stay; the entity IDs follow the names, on an existing installation
once with the update (see [Entity IDs follow the names](#entity-ids-follow-the-names)),
and a name of your own stays. A boiler alone and a heat pump keep the names.
*Deutsch:* Bei einer Hybridanlage ist die erzeugte Wärme der
Gateway-Sammlungen die Wärme des Kessels; die Entitäten heißen seit
0.9.3-beta.8 zum Beispiel *Kessel – Gesamt – Erzeugte Wärme*, ebenso die
Zeitraum-Entitäten und Statistiken. Unique IDs bleiben; die Entity-IDs folgen
den Namen, bei einer bestehenden Installation einmalig mit dem Update.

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

### Deutsch: Energie-Dashboard

Welche Entitäten sich für das Energie-Dashboard von Home Assistant eignen
(**Einstellungen → Dashboards → Energie**):

| Zweck | Entität | Statusklasse |
|---|---|---|
| Strom der Wärmepumpe (**Einzelne Geräte**) | **Gesamt – Stromverbrauch**; getrennt nach Heizen und Warmwasser: **Heizung – Stromverbrauch** und **Warmwasser – Stromverbrauch** | `total_increasing` |
| Elektrischer Zuheizer allein | **… – Stromverbrauch elektrischer Zuheizer** | `total_increasing` |
| Gas eines Kessels an einem K30/K40-Gateway, dessen Energiezähler einen Brenneranteil melden | **… – Brenner** (unter Gasverbrauch, kWh) | `total_increasing` |
| Gas, wenn das Gerät nur die aktuelle Leistung meldet | **Energie (geschätzt aus aktueller Leistung)** (siehe oben) | `total_increasing` |
| Wallbox | **Insgesamt geladene Energie** (siehe [Wallboxen](pointt-wallboxes.md)) | `total_increasing` |
| Erzeugte Wärme | **… – Erzeugte Wärme** | `total` |
| Erzeugte Wärme ohne Abtau-Einbrüche | **Netto-Wärme Heizen/Warmwasser/Pool (berechnet)**, standardmäßig deaktiviert (siehe [berechnete Werte](calculated-values.md#net-heat-counters)) | `total_increasing` |

Hinweise:

- Die Wärmezähler haben die Statusklasse `total`, nicht `total_increasing`,
  weil die erzeugte Wärme beim Abtauen kurz fällt. Mit `total_increasing`
  würde dieser Einbruch als neuer Zählerzyklus gelten. Home Assistant
  zeichnet ihn als kleinen negativen Betrag auf, daher kann das Dashboard
  kleine negative Stundenwerte der Wärme zeigen. Wärme ist kein Strom: Die
  Netz- und Gasfelder des Dashboards sind dafür nicht gedacht; die
  Netto-Wärmezähler liefern dieselben Werte ohne die Einbrüche.
- Fällt der Quellzähler einer `total_increasing`-Entität nach einem Rücksetzen
  oder Gerätetausch auf einen niedrigeren Wert, beginnt Home Assistant einen
  neuen Zählerzyklus und zeichnet keinen negativen Verbrauch auf. Bei einer
  `total`-Entität erscheint ein solches Rücksetzen als ein großer negativer
  Betrag; korrigiere ihn unter **Entwicklerwerkzeuge → Statistiken** (Summe
  der Statistik anpassen). Ein einzelner niedriger oder Null-Wert gilt nicht
  als Rücksetzen (siehe oben).
- Eine neue oder neu aktivierte Entität erscheint erst nach ihrer ersten
  Statistik in der Auswahl des Dashboards, das kann bis zu einer Stunde
  dauern. Frühere Zeiträume lassen sich nicht nachfüllen.
- Verwende deinen Netzzähler als Netzbezug des Dashboards. Der Strom der
  Wärmepumpe ist darin enthalten; füge ihn nur als einzelnes Gerät hinzu,
  nicht als zweite Netzquelle.
- Gaskessel: nur eine Gasquelle eintragen. Melden die Energiezähler einen
  Brenneranteil, gehört **… – Brenner** ins Dashboard; die Schätzung aus der
  aktuellen Leistung gibt es nur ohne einen solchen Zähler. Die
  Zeitraum-Entitäten *Brennerenergie* der Aufzeichnungen (gestern, Monat,
  Jahr) haben keine Statusklasse und gehören nicht ins Dashboard. Der
  Kessel-Hilfsstrom ist Strom, höchstens ein einzelnes Gerät. Den
  Energieverlauf der Raumregler (`/energy/history`) liest die Integration an
  K30/K40-Gateways nicht: Keine mir bekannte Anlage meldet ihn dort.
- Die Energiezähler von K30/K40-Gateways kommen aus der Cloud in ganzen kWh,
  und die Stundenwerte der Cloud können ein bis zwei Stunden später
  eintreffen. Die letzten Stunden im Dashboard können deshalb zu niedrig
  wirken und holen später auf; ein Tag kann um etwa 1 kWh von der Anzeige am
  Gerät abweichen.

#### Zuheizer-Leistung und -Verbrauch sind berechnet

*Leistung Zuheizer* (`/heatSources/eHeater/powerElecActual`, auch der grobe
Wert) und die Zähler *Stromverbrauch elektrischer Zuheizer* (`eheater` in
`/heatSources/emon/…`) sind keine Messwerte. Die Regelung berechnet sie aus
der eingeschalteten Stufe und der Nennleistung des Heizstabs (Stufe ×
Nennleistung) und zählt sie auf. Sie zeigen, was die Regelung anfordert, nicht
was fließt: Sind die Sicherungen oder der Sicherheitstemperaturbegrenzer des
Heizstabs aus, zeigt die Anlage trotzdem 3, 6 oder 9 kW und zählt weiter
Energie. Bei meiner Anlage zeigte eine Extra-Warmwasserladung bei
ausgeschalteten Heizstab-Sicherungen etwa 20 Minuten lang 3 → 6 → 9 kW, und
der Warmwasserzähler des Zuheizers stieg um 2,62 kWh, während der Speicher
nicht schneller aufheizte als ohne Heizstab. Die Stromverbrauch-Entitäten mit
`eheater`-Anteil, die aktuelle Leistungszahl und die Arbeitszahlen enthalten
denselben berechneten Anteil. Für den echten Verbrauch des Heizstabs hilft nur
ein Energiezähler in seinem Stromkreis. Namen, Einheiten und Entity-IDs bleiben
unverändert.

#### Starts pro Tag und CO2 mit den Bordmitteln von Home Assistant

Ich lege dafür keine Entität an; Home Assistant kann beides aus den
Entitäten oben ableiten.

- **Starts pro Tag:** Lege einen **Utility Meter**-Helfer an
  (**Einstellungen → Geräte & Dienste → Helfer → Helfer erstellen → Utility
  Meter**) mit dem Zähler **Anzahl der Starts** des Wärmeerzeugers als
  Eingangssensor und täglichem Zurücksetzen. Sein Zustand ist die Zahl der
  Starts seit Mitternacht, der Wert des letzten Zyklus bleibt als Attribut
  erhalten. Viele Starts pro Tag mit kurzen Laufzeiten deuten auf Takten hin.
- **CO2:** Das Energie-Dashboard zeigt den CO2-Anteil des Netzstroms, wenn du
  in den Netzeinstellungen des Dashboards eine CO2-Signalquelle hinzufügst
  (zum Beispiel die Integration *Electricity Maps* von Home Assistant). Diese
  Integration ruft dafür keinen externen Dienst auf und braucht dafür kein
  Konto und keinen Schlüssel. Der Strom der Wärmepumpe ist im dort
  eingetragenen Netzbezug enthalten. Einen festen CO2-Faktor je Wärmeerzeuger
  gibt es nicht; eine CO2-Signalquelle im Energie-Dashboard bildet den
  tatsächlichen Strommix ab.

<!-- site:catalog-3 -->

## Calculated values

The activity of each heating circuit (also the `hvac_action` of the
climates), the defrosts of a heat pump, net heat counters without the
defrost dips, the average run time per start, the supply above its
setpoint, the current COP, the performance factors per period and the
primary circuit spread are worked out from readings the integration reads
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
| Hybrid system | `/heatSources/hybrid/*`, `/system/energyTariff/*` | Active source, bivalence point, strategy, outdoor state, variant, and reminder state, and the energy prices; from 0.9.2-beta.3 a strategy select and price numbers (electricity, gas, oil, and the feed-in tariff, which is `energyTariff/pv`) when the cloud reports them writable with limits; since 0.9.3-beta.7 gas and oil follow the gateway family and the heat source type, the strategy offers two basic strategies without a list, and an XCU on an old K30/K40 firmware locks both with a repair notice; the strategy is enabled by default since 0.9.3-beta.8, the prices stay disabled; writing the electricity price is confirmed on a real installation, the other controls are expected but untested (see [heating controls](heating-controls.md#hybrid-systems-strategy-and-energy-prices)). On a room controller of a hybrid (since 0.9.3-beta.7) the low-noise mode `/heatSources/hybrid/lowNoise/shortcut`: a sensor and, where writable, a mode select and a duration number, both enabled by default since 0.9.3-beta.8 (see [heating controls](heating-controls.md#hybrid-systems-on-a-room-controller-low-noise-mode)) | 60 s to 15 min; read-back after a change |
| Pool via heat source | `/heatSources/poolTemperature`, `poolSetpointTemperature`, `poolStatus` | Pool temperature, target, and state; from 0.9.2-beta.3 the target as a number (enabled by default since 0.9.3-beta.8) when the gateway reports it writable with limits (see [heating controls](heating-controls.md#silent-mode-low-noise-operation-and-pool)) | 60 s |
| System | `/system/healthStatus`, `appliance/*`, `iSRC/installationStatus`, `sensors/temperatures/*` | Health, equipment metadata, installation status, and temperatures | 60 s (the outdoor temperature `outdoor_t1` 15 min) or startup only |
| Noise and power | `/system/lowNoise/*`, `silentMode/*`, `powerGuard/active`, `powerLimitation/active` | Operating state, configured time/duration, power reduction, and a capability-gated Silent Mode select; from 0.9.2-beta.3 numbers for the power reduction and the start and stop time of the silent mode window, a low-noise mode select and a low-noise duration number, enabled by default since 0.9.3-beta.8 and only when the gateway reports them writable with limits or a list (see [heating controls](heating-controls.md#silent-mode-low-noise-operation-and-pool)) | 60 s to 15 min; read-back after a change |
| Variable tariff | `/system/variableTariff/ch/*`, `dhw/*`, `currentPriceCatagorization`, `priceInfo`, `tariffId` | Current category, optimization state, price-dependent setpoints, and status; since 0.9.3-beta.7 the writable settings as controls (mid-, low- and high-price setpoints as absolute numbers, four switches, the tariff only with a list), the two optimisation switches enabled by default since 0.9.3-beta.8, the others disabled, expected but untested (see [heating controls](heating-controls.md#variable-electricity-tariff)) | 60 s to 15 min; read-back after a change |
| Solar | `/solarCircuits/{sc}/collectorTemperature`, `dhwTankBottomTemperature`, `dhwTankTemperature`, `maxCylinderTemperature`, `maxTemperatureReached`, `pumpModulation`, `solarYield` | Temperatures, pump output, limit state, and yield; since 0.9.3-beta.7 the tank temperature a solar circuit reports (`dhwTankTemperature`) is read as an optional value and shown as **Solar tank temperature** (enabled, °C; expected, untested on a real installation) | 60 s; yield 5 min |
| Pool | `/pool/currentTemp`, `setpointTemp`, `enabled`, `additionalHeater/poolMode` | Temperature, target, enabled state, and auxiliary-heater mode; a target number (°C, reported limits and step) and an on/off switch when the cloud reports them writable (the switch only for exactly `on`/`off`); from 0.9.2-beta.3 also a select for the pool mode over the values the gateway lists (enabled by default since 0.9.3-beta.8) | 60 s to 15 min; read-back after a change |
| Ventilation | `/ventilation/operationModes/manual/fanSetpoint`, `/ventilation/{zone}/*` | Fan levels, filter time, air-quality/humidity limits, mode, and supply temperature; since 0.9.2-beta.3 an operating mode select (enabled by default; only the modes the unit lists, see [ventilation](heating-controls.md#ventilation-operating-mode-and-filter-time)) and a maximum filter run time number (disabled), both when the cloud reports them writable; since 0.9.3-beta.7 a summer bypass release switch (`summerBypass/enable`, the manual release, not the flap position) and a summer bypass duration number, both disabled, expected, untested on a real installation; on an iCom gateway or a ModBus bus the ventilation is read only and has none of these controls (see [ventilation](heating-controls.md#ventilation-operating-mode-and-filter-time)); the exhaust fan level is a read-only sensor, and the read-only demand, air-quality, humidity and temperature readings are disabled diagnostic sensors | 60 s to 15 min; read-back after a change |
| Room zones | `/zones/{zone}/*` | Average temperature/humidity, target, child lock, heating/cooling mode and temporary setpoint; since 0.9.2 a climate entity per zone and a "Clear temporary setpoint" button (see [zone controls](zone-controls.md#zone-climate)); since 0.9.3 the child lock reads as Active/Inactive, a **Child lock** switch (enabled by default, only when the controller reports the path as writable with exactly these two values) and humidity placeholders (`0`, `-1`, `255` …) show as unknown (see [zone controls](zone-controls.md#child-lock-and-humidity)) | 60 s to 15 min; read-back after a change |
| Room devices | `/devices/{device}/*` | Room temperature/humidity, battery, connection state, errors, and static device information; since 0.9.2 a **Battery low** binary sensor (diagnostic, enabled), a **Radio signal** sensor in dB (diagnostic, disabled) and, from 0.9.2-beta.3, **RF connection lost since** as a timestamp (unknown while the controller reports its placeholder); on a zone controller the entities are named after the device's zone (see [zone controls](zone-controls.md#radio-room-devices)) | 60 s to startup only |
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
`off`, `auto`, `on` value set. Auxiliary-heater operation mode requires
`off`, `manual`, `auto`. Maximum supply temperature requires complete numeric
PointT limits within the broad plausibility range of number controls. Matching read-only sensors remain available as disabled
diagnostic entities; the maximum-supply-temperature number is also disabled by
default because it changes an installer-level limit.

The plant's own `/recordings/...` are shown as period entities (yesterday,
previous and current month and year) and can be imported into the long-term
statistics on request; see [Plant recordings](recordings.md).

## Sensitive diagnostic values

Serial number, gateway UUID, country, and sanitized system information are
created as diagnostic entities disabled by default. They appear only when the
user deliberately enables them. The System information entity never
includes the place fields (`Tok`) of `/system/info`; the place and type
number of each component appear only in the attribute `components` of the
heat generator sensor. Wi-Fi data, SSIDs, IP and MAC addresses, license text,
terms of use, and additional administrative data remain completely excluded.
Container resources are used only for dynamic discovery.

The **System information** state is a short text made from the product or
module name and version, for example `K40 · Version 15.00.01`. Additional
sanitized details are attributes on the same entity. The resource is read only
at startup.
