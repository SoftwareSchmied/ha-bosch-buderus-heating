# Faults and notifications

Bosch/Buderus Home Comfort reads current PointT notifications without changing or
acknowledging them. The appliance display and manufacturer service information
remain authoritative.

## Entities

- **System fault** is on for a fault, critical fault, or a room controller's
  notification whose class is unknown. Warnings and maintenance alone leave
  it off. How a numeric class is read depends on the kind of gateway (see
  [notification classes](#notification-classes)). On a room controller, a
  notification meant for the installer also leaves it off (see
  [display levels on room controllers](#display-levels-on-room-controllers)).
- **Active faults** counts the notifications represented by System fault and
  exposes bounded details in its `faults` attribute.
- **Active notifications** counts every current warning, maintenance message,
  fault, critical fault, and unknown notification. Its `faults` attribute
  also lists the history entries the gateway reports, after the current ones
  (see [current and history entries](#current-and-history-entries)), and
  `history_count` counts them.
- **System notifications** emits `appeared` and `resolved` events. It stays
  available during a cloud outage, because an event has no value that could
  be outdated, and without the cloud it reports the events of the local error
  list.

Details can include the code, subcode, normalized severity, component class,
summary, and first Home Assistant observation. At most 25 entries are attached
to an entity state; `truncated: true` indicates additional entries.

Room controllers of the RRC 2.0 platform report the faults of their radio
devices with display code A84; known cause codes get their own summary (for
example "Battery of a radio device low" or "Valve of a radiator thermostat
moves too stiffly"), other ones "Radio device fault (code …)". Cause codes
for a too low water pressure read "Water pressure too low". These
controllers also get the binary sensors Locking fault, Blocking fault,
Maintenance due and Refill needed; see
[room controllers](room-controllers.md#system-faults-and-maintenance). The
texts are expected, untested on a real controller.

Fault code 3161 reads "Battery of a radio device low (seen on a CR 20 RF)".
It is documented on a CR 20 RF: a user replaced its batteries and the code
left the active faults.

A maintenance message, warning or information without a text of its own is
named by its kind, for example "Maintenance message (code 1234)" or
"Warning (code 5000)", never "Unknown fault". Only a fault or a room
controller's notification of an unknown class reads "Unknown fault (code …)".
A row of a device's error list that names an error type instead of a numeric
code reads "Device error (…)" with that type, for example "Device error
(defectiveTempSensor)", and has no link to the code search.

### Notification classes

A notification carries its class (`fc`), either as a name such as `WARNING`
or `FATAL`, or as a number. Names keep their meaning everywhere. Numbers are
read per kind of gateway:

| Class | K30, K40, iCom, WDDW2 and water softeners | Room controllers (RRC 2.0) |
|---|---|---|
| 1–6 | fault (`locking`) | fault at display level 8 |
| 7–12 | fault (`blocking`) | fault at display level 8 |
| 13–16 | warning | fault at display level 8 |
| 17–20 | maintenance message | 18 and 20 maintenance; 17 and 19 a fault at display level 8 |
| 21 and above | general message (`generic_error`), a warning | fault at display level 8 |
| missing, no number, 0 or below | warning, marked `class_unknown` | fault at display level 8, otherwise information |

On every gateway but a room controller, the display level does not change
the class: the real fault 6249 of a K40 came with class 12 and display level
4 and is a fault. A notification without a usable class is a warning there:
it is listed in **Active notifications** and raises an event with severity
`warning`, but does not turn on System fault. Its entry carries
`class_unknown: true`, its summary reads "Warning, class unknown (code …)" and
it keeps the link to the code search. Notifications stored by an earlier
version take their new class with the first complete read, without a new
event.

A general message (class 21 and above, or the name `GENERIC_ERROR`) is a
warning like in the app: it is listed in **Active notifications**, raises an
event with severity `warning` and does not turn on System fault. Its summary
reads "General message (code …)". On an air conditioner, classes 19 and 20
stay a fault (the Wi-Fi module, see below); 21 and above is a general message
there too. A general message stored as a fault by an earlier version takes
the warning with the first complete read, without a new event.

### Current and history entries

Some gateways also list notifications that have ended, marked with the field
`act`: `A` is current, `H` is history. A history entry stays listed in the
`faults` attribute of **Active notifications** with `state: history`, but it
does not count in its state, does not turn on System fault, raises no event
and does not show in the bell notification. A current notification that turns
into a history entry raises one `resolved` event; one that is current again
raises `appeared` again, as a new incident: `first_seen` is when Home
Assistant saw it current again and `occurred_at` the time of its new entry,
not those of the entry that ended. Versions before 0.9.3 showed
history entries as current: after the update, each of them ends once with a
`resolved` event. When the cloud and the
[local error list](#local-error-list) both report an entry, it is current while
either of them reports it as current: it ends once both list it as history (or
the cloud no longer lists it), and a fault that recurs on either of them
appears again at once. Without the cloud, or while the cloud has no fault
source of its own (see [local error list](#local-error-list)), the local
list's `act` alone decides.

- iCom gateways (KM200 and others): only `A` is current; any other value is
  history.
- Every other gateway except room controllers (K30, K40, WDDW2, water
  softeners): `H` is history; `A` or no `act` is current. Any other value
  stays current, and the entry carries `unknown_act` with the value as
  reported (or `other` for a value that is no short text or number).
- Room controllers: `act` is ignored; every entry is current.

Each entry also names its display level as `display_level`: `user` (8),
`installer` (4), `expert` (2), `hidden` (0) or `unknown` (missing or another
value). The display level is information only and never hides a
notification. The diagnostics count the history entries under `history` and
the current notifications below the user's level under
`below_user_display_level`, on every gateway. Unlike the HomeCom Easy and
MyBuderus apps, which only show notifications meant for the user (display
level 8), the integration lists every notification and marks its display
level. Except on room controllers (see
[below](#display-levels-on-room-controllers)), a notification at another level
still counts as a problem: the real fault 6249 of a K40 came with level 4.

### Summary alarm of an iCom system on a CAN bus

An iCom gateway that reports the bus CAN has no notification list; its
system reports a summary alarm (`/systemStates/summaryAlarm`). Only the
exact value `ON` is an active fault: one fault without a code, with the
summary "Summary alarm of the system: the details are on the controller's
display". Any other value (also `on` or `OFF`), an empty one or a
missing reading is no fault, and two readings without the alarm end it.
There is nothing to acknowledge. No other gateway reads this path (expected,
untested on a real installation).

### Display levels on room controllers

*Expected, untested.* A notification carries a display level: 8 is meant for
the user, 0 is not displayed, 2 is meant for experts and 4 for installers. On
a room controller of the RRC 2.0 platform, a notification with a numeric
class other than 18 and 20 and an explicit level 0, 2 or 4 counts as
**information**: **Active notifications** and the diagnostics still list it
(the diagnostics count it as `below_user_display_level`), and System
notifications reports it, but it does not turn on System fault, does not
count as an active fault and does not show in the bell notification. A
notification without a display level, or with a level other than 0, 2, 4
or 8, is information as well, also with class 18 or 20. A notification
without a usable class is a fault at level 8 and information at any other
level. Class 12 follows this rule like every other number; named classes
keep their meaning, and 18 or 20 stay maintenance at the levels 0, 2, 4
and 8. Which levels a TC100.2 or a CT200 sends still
has to be confirmed on a real controller.

## Where do I find faults?

The bell notification is not an archive: once it is dismissed, or after a
Home Assistant restart, it is gone. The faults themselves stay available in
two places.

### Current faults

Open the **Active faults** entity (German: "Aktive Störungen") and expand
**Attributes**. The `faults` attribute lists every current fault with:

| Field | Meaning |
|---|---|
| `code`, `subcode` | Fault code and subcode as reported by the system |
| `severity`, `severity_label` | `fault`, `critical` or `unknown`, with a translated label |
| `component` | Reporting component class, or `unknown` |
| `summary` | Short description for verified codes; otherwise the kind of message with its code, such as "Unknown fault (code …)" or "Maintenance message (code …)", without an invented explanation |
| `first_seen` | When Home Assistant first saw the fault |
| `occurred_at`, `time_source` | Time reported by the system, if any, and where the time comes from |
| `display_level`, `state` | Display level (`user`, `installer`, `expert`, `hidden`, `unknown`) and `active` or `history` |
| `class_unknown`, `unknown_act` | Only when set: no usable class (a marked warning), an unknown `act` value |

`status` repeats the summary of the first entry. **Active notifications** has
the same attribute for all current notifications, including warnings and
maintenance messages, and adds `severity_counts`. In a template:

```jinja
{{ state_attr('sensor.heating_active_faults', 'faults') }}
```

### Past faults

**System notifications** is an event entity. It fires `appeared` when a
notification is first seen and `resolved` once its end is confirmed. Each
event carries `event_type`, `code`, `subcode` (when reported), `summary`,
`severity`, `severity_label`, `component`, `observed_at`, `time_source` and,
when the system reports a time, `occurred_at`. It covers every notification
class, so filter on `severity` if you only want faults.

The entity's **history** and the **logbook** record every event with its
time, and each recorded state keeps these details as attributes. They reach
back as far as the Home Assistant recorder keeps data, by default 10 days
(`purge_keep_days` in the
[recorder configuration](https://www.home-assistant.io/integrations/recorder/)).
The integration keeps no fault history of its own.

To find the entity ID, open **Settings → Devices & services → Entities** and
search for "System notifications" (German: "Anlagenmeldungen").

### Keeping a permanent record

The following automation writes each event as a readable logbook entry and
sends it as a push notification; replace the example entity ID with yours.
Logbook entries are purged with the recorder as well. A push notification
stays on the phone, and a notify target of the
[File integration](https://www.home-assistant.io/integrations/file/) can
append the same message to a file.

```yaml
automation:
  - alias: "Record heating notifications"
    triggers:
      - trigger: state
        entity_id: event.heating_system_notifications
        # Not when the entity returns from unavailable or unknown, for example
        # after a restart: that shows the last event again, not a new one.
        not_from:
          - unavailable
          - unknown
    actions:
      - variables:
          text: >-
            {% set info = trigger.to_state.attributes -%}
            {{ 'Appeared' if info.event_type == 'appeared' else 'Resolved' }}:
            {{ info.summary }}
            {%- if info.code %} [code {{ info.code }}
            {%- if info.subcode %}, subcode {{ info.subcode }}{% endif %}]{% endif %}
      - action: logbook.log
        data:
          name: "Heating"
          entity_id: event.heating_system_notifications
          message: "{{ text }}"
      - action: notify.notify
        data:
          title: "Heating notification"
          message: "{{ text }}"
```

### Decoding codes

For verified codes, `summary` already contains a short description. Unknown
codes are shown without an invented explanation.

These codes have a short, independently worded summary of their documented
meaning, each only on the kind of gateway it belongs to:

- 5061 on every gateway: a critical safety fault of the heat pump (leave the
  installation room, do not switch electrical devices there, keep vents
  clear, call a qualified installer). It is always **critical**, whatever its
  class or display level.
- Heat pump codes with origin 8 on K30, K40 and iCom gateways: 1018, 5011,
  5012, 5014, 5017, 5018, 5050, 5051, 5056, 5057, 5059 (flammable gas
  escaping), 5060 (emergency operation with the electric heater), 5062,
  5063, 5065, 5068, 5070 (permanent safety shutdown) and 5071.
- Single-room control on K30, K40 and iCom gateways: 1300–1304, 1311–1314,
  1321–1324, 1331–1334, 1341–1344 and 1351–1354. These are always warnings.
  On K30 and K40 gateways, as in the app, the codes between the groups
  (1305–1310 and so on up to 1350) are warnings as well, with the summary
  "Single-room control: message (code …)"; on iCom gateways they keep their
  class and get no summary.
- Room controllers (RRC 2.0), except with display code A84: 1180, 2983, 5103,
  5135, 5152, 5165, 5453, 5480, 5481, 5485, 5489 and 5514; all but 5489 add
  "contact a qualified installer if needed".
- Water softeners: display codes E1 to E10 (expected, untested).
- Water heaters (WDDW2): the display codes with one meaning on every kind of
  water heater that uses them: E01 to E05, E07 to E11, E13 to E22, E24, EA2
  to EA5, A0, A2 to A6, A8, A9, AA, AD, BB, BC, C1 to C3, C5, C7 to C9, CA,
  CE, CF, E0, E5, E7, E9, EA, EB, ED, EE, EF, F2, F3, F9 and FA (expected,
  untested). The gateway does
  not say which kind of water heater it is, so a code with different
  meanings on different kinds (for example E1 or A1) keeps no summary.
- Air conditioners on their own PointT gateway: a refrigerant leak (display
  code EHC1 or EHC2, always **critical**) and classes 19 and 20, a fault of
  the Wi-Fi module (press the AUX button on the indoor unit for more than 10
  seconds; if the fault remains, contact a qualified installer); a
  refrigerant leak comes first (expected, untested).

The stage still follows the class (see
[notification classes](#notification-classes)), except for 5061, the
single-room groups and a refrigerant leak of an air conditioner. Look them up in the official
[Bosch error-code search](https://www.bosch-homecomfort.com/de/de/wohngebaeude/service-und-support/bosch-fehlercode-suche/),
which lists possible causes and remedies, or in the troubleshooting chapter of
your appliance's installation and service manual, which has the complete list.
The appliance display remains authoritative.

For a fault with a code that has no verified summary, the fault entities carry
the attribute `code_search_url` with the link of that search: the fault binary
sensor, the entries of the fault list sensor and the fault event. The
summaries listed above keep the link as well, also for a warning or
maintenance message, and so does a warning whose class is unknown. The
attribute is missing for the other verified codes (such as 6249) and for other maintenance, warning and information messages. The
integration keeps no code table of the manufacturer.

## Home Assistant bell notifications

Fault notifications are enabled by default. Open **Configure**, then
**Notifications** to turn them off for an installation. With multiple
installations, select those you want notifications for. This local setting
remains accessible while the integration is offline and takes effect without
a reload or an additional cloud request. **Manage holiday periods** remains
available as a separate configuration menu item.

Each installation has one notification containing its active faults, critical
faults and notifications with an unknown class, matching the System fault
sensor. Warnings and maintenance alone do not create a bell notification.

The option **Also show warnings and maintenance in the bell notification**
in the same dialog, off by default, adds warnings and maintenance messages
of all installations. They follow the same rules as faults: the same
details, the same dismissal and the same confirmed resolution. Faults are
listed first; with warnings or maintenance messages the title speaks of
notifications instead of faults. A fault after a dismissed warning shows the
notification again. Changing the option takes effect at once; turning it off
removes a notification that only showed warnings or maintenance. A dismissed
warning or maintenance message stays dismissed when the option is turned off
and on again, as long as it is still reported. Once a notification has listed
a warning or a maintenance message, its other texts speak of notifications
as well: when everything has ended it reads "notifications cleared" instead
of "faults resolved", and entries whose current status is not confirmed are
"last reported notifications".
Details include known descriptions and codes, with a link to the device page.
Unknown codes are not given an invented explanation.

The notification is updated only when its content changes. Dismissing it
suppresses the same incidents across subsequent polls and Home Assistant
restarts. Resolving only part of that dismissed list does not recreate it.
A new incident, a recurrence after confirmed resolution, or a higher severity
can show the notification again. Turning the option off removes the
notification; explicitly enabling it again shows remaining faults.

After two complete, valid confirmations that all reported faults have ended,
a notification that is still visible changes to a resolved message. Codes,
subcodes and known descriptions remain available in that message. When only
some faults have ended, active faults and confirmed resolutions appear in
separate sections. A fault that is still reported with a changed classification,
such as a warning, remains separately labelled until its absence is confirmed.

Each entry shows when Home Assistant first detected it; resolved entries also
show when Home Assistant confirmed resolution. These are observation times,
not the exact appliance start or repair times. The Home Assistant time zone
and the UTC offset at each observation distinguish repeated hours during a
clock change. A recurrence of the same code keeps its own observation times.

The visible message retains the latest 25 resolved incidents, with a count of
older omitted entries. Those details exist only in memory for that message
and are cleared when it is dismissed, notifications are disabled, or the
integration is unloaded or Home Assistant restarted. This is not a permanent
fault archive. A dismissed notification is not recreated just to announce
resolution. Resolved messages are not restored after a Home Assistant restart.
Already lost details from an older version cannot be recovered by updating.

Retained faults whose current status could not be fully confirmed are
explicitly described as last reported faults. Missing, invalid or failed
responses never establish resolution. Notifications use the existing tracker,
polling intervals and read-confirmation rules, and do not acknowledge or reset
anything on the appliance.

Bell notifications and dismissals are shared by all Home Assistant users.
Their text uses the Home Assistant system language, while the configuration
dialog follows the user's profile language. Every language of the integration
is available.
Mobile push notifications remain available through your own automations.

Only opaque incident fingerprints, dismissed severities and the local option
revision are added to private Home Assistant storage. This does not store
cloud payloads, device identifiers or tokens. Existing sensors and lifecycle
events remain available independently of this option.

## Restarts, interrupted writes and recovery

A normal Home Assistant shutdown flushes pending fault and dismissal state.
After a restart, restored active faults are labelled unconfirmed until fresh
reads establish their current state. A restart does not preserve a partially
completed resolution check: two complete, valid reads are still required.

State writes are delayed briefly and use Home Assistant's storage helper,
which writes a temporary file before replacing the destination. An abrupt
process termination recovers the last completed files. If a dismissal or a
new incident had not been written yet, the notification may appear again and
its first observation time may be reset. The same limitation applies after
a failed disk write. The two stores are not a single atomic transaction.
Missing or unreadable local storage does not prevent fresh cloud fault
detection, but cannot restore information that was never saved.

This was checked by stopping the process at every step of a write and with
corrupt or unwritable files, not with a physical power loss or a failing
storage controller.

## Local error list

With a local access, the gateway's local error list (`/notifications`) is a
second source of the same faults. It is read every minute anyway and uses the
same fields as the cloud, so one fault reported by both appears once and raises
one event. A fault only the local list reports appears as well.

A fault ends only when every source taking part confirms its absence in two new,
complete readings. A late or repeated local reading is no new evidence and
changes nothing, and a local access that is not ready confirms nothing until its
next new reading. A short pause of the local access (for example after a server
error of the gateway) does not count as not ready: like the values, the list
read before stays valid within its maximum age of 15 minutes (at least three
readings), so without a cloud the fault entities keep their state
(#168). While one source still reports a fault, the display counts as confirmed.
The local list never stands in for an unreadable cloud read: it covers only the
system-wide error list, not the cloud's other fault sources. If the cloud has
no fault source of its own, because it has never delivered one (it refuses or
does not offer its error list) or its sources no longer exist (see
[fault sources that no longer exist](#fault-sources-that-no-longer-exist)),
the local list is the only source of these faults: as without the cloud, a
fault it reported ends once the list marks it as history or no longer lists it
in two new readings, and a fault only the cloud knew stays. A cloud error list
that has only got no answer so far (a server error, a request limit, no answer
in time or a sign-in that is due) still counts while the cloud keeps reading
it: until it answers, refuses or is not found, the local list alone ends
nothing, so a fault the cloud then still reports as current does not end in
between and appear again.

The local list takes part while it delivers new readings. After 15 minutes
without one (or three local query intervals, if that is longer), for example
during a lasting network problem, the cloud decides alone again, as without a
local access, until the next local reading. This age is measured independently
of clock changes. Switching off or
removing the local access hands the decision back to the cloud at once, and a
gateway that offers no local list leaves it to the cloud from the start. After a
Home Assistant restart, faults only the local list reported stay until the local
list confirms their absence or stays silent for those 15 minutes, so a restart
neither ends nor repeats them.

Without the cloud (a switched-off cloud access, also when it is switched off
while Home Assistant runs, or a cloud that needs a new sign-in or does not
answer once the stored inventory is older than 30 days, see
[source selection](source-selection.md)), the local list decides alone and
the fault entities show its state only while it is current.
Its first complete reading sets the known faults without events; a fault ends
only when it was reported by the local list and is then missing from it, so a
fault only the cloud knew stays until the cloud answers. When the cloud
returns, it continues with these faults. While the cloud starts, the plant
keeps showing the faults it handed over unchanged, for at most 15 minutes, so
a fault that changes in that short time is announced once, by the cloud.
While a cloud that is still switched on needs a new sign-in or does not answer
(and the stored inventory is recent), the cloud stays responsible: the local
list never ends a fault it reported, and the fault entities are unavailable:
after a rejected sign-in at once, without an answer once the last confirmed
state is older than its limit (see
[timing and reliability](#timing-and-reliability)).

The bell notification follows the local list in the same way when the plant
is shown without the cloud, with the same notification setting per
installation. A fault only the cloud knew stays in it as not confirmed, and a
notification you dismissed is not shown again for the same faults when the
cloud takes over.

The room devices' own error lists (`/devices/…/errors`, read locally where a
gateway offers them) are shown as extra information only: the active entries
appear in the `device_errors` attribute of the active faults sensor, as the
device number and the error type (for example `defectiveTempSensor`). They do
not count as faults, raise no event and no notification. Only an entry whose
value is `active` and whose allowed values are just `active` and `inactive` is
shown; any other entry (such as a valve status like `valveTight`) is not,
because its meaning as an error is not documented. They have not been seen on
a real device yet.

Where the cloud offers a device error list, the same rule decides which rows
are faults: only a row whose value is `active`, and whose allowed values (if
given) are just `active` and `inactive`, is a fault. Every other row, for
example a valve status, is no fault. The fault is named by the row's error
type (`errorType`, or `type` in an older shape), and it belongs to its device:
the same error type on two room devices is two faults. A row that is active
but names no error type counts as malformed, so it never confirms that the
other faults have ended. These rules follow the gateway's documented error
list; they have not yet been checked against a real cloud answer from a system
with radio room devices.

Before 0.9.0 such rows were identified by their occurrence ID alone, and any row
not marked `inactive` was read as a fault. A device error stored by a version
before 0.9.0 that is still active keeps its stored identity and first-seen time
until it ends, so it is not announced again and a dismissed notification stays
dismissed; only its name is corrected. A stored valve status or other row that
is no fault any more ends with a normal `resolved` event after two complete
reads. Where two devices shared one stored incident, it stays with one of them
and the other device's error is announced once as a new fault.

No Wi-Fi lists, network data, serial numbers
or update logs are read for faults. Diagnostics show the state of the local list
under `local_error_list` (`not_attached`, `success`, `partial`, `no_answer`,
`stale`, `restored`) and the number of faults it reports under `local_faults`.

## Timing and reliability

PointT is checked every five minutes during normal operation and every minute
while a fault is active (with the cloud-friendly profile every two minutes).
Only a real fault counts for this (a fault, a critical or an unknown
notification); a maintenance, warning or information message alone keeps the
five minutes, so a lasting maintenance notice does not read the fault sources
every minute for weeks. A new notification is emitted once. An existing
notification must be absent from two consecutive complete successful reads
before `resolved` is emitted.

A Home Assistant manual entity refresh makes the coordinator's dynamic groups,
including notifications, immediately due. Cloud backoff and circuit-breaker
protection still take precedence.

Temporary network failures, rate limits, unsupported optional resources,
malformed individual entries, and partial batch responses do not clear an
existing fault. The normalized active baseline is stored privately so a Home
Assistant restart does not repeat events that are still active.

The baseline also stores hashes of the required source paths so a restart
cannot forget an unreadable source. Device identifiers and raw source paths
are not included in that stored evidence. A failed or malformed notification
read restarts the two-read confirmation sequence; unrelated polling does not.
Without a valid baseline, an unreadable response leaves the aggregate state
unavailable instead of reporting that the system is healthy.

During a short cloud outage the fault entities keep the last state that a
complete read confirmed, as long as the requests only get no answer (also
HTTP 408 or 499, no answer in time, like a gateway timeout): for
15 minutes after that read (3 minutes while a fault is active, 6 with the
cloud-friendly profile), see
[validity of readings](reading-validity.md#display-values-of-several-readings).
Nothing is resolved or announced meanwhile. The first cycle that answers
again reads the fault sources at once, after its other readings. An explicit
answer such as 403, invalid entries, a rejected sign-in or a stopped cloud
connection end that state at once, and the entities are unavailable until
the next complete read.

A gateway timeout (504) or no answer in time (408, 499) of the fault sources
pauses them for 15 minutes only when other readings of the same cycle answered. When they are read after the
other readings and keep failing with any server error (5xx) or without an
answer in time (HTTP 408 or 499) while those answered, they are paused for 15
minutes as well, also when several fault sources fail together. A fault
source whose single read still answered keeps its normal interval, and the
cycle reads its other readings as usual.

The discovery also reads the fault sources of the components it found (for
example `/heatSources/hs1/activefailure`). Such a source whose read got no
answer (a server error, a timeout or left out of the answer) is read again 15
minutes later, then after one more hour and after six more hours, and from then
on every six hours until it answers or the next discovery (a restart, a firmware
change or a rescan) reads it itself. Up to the third of these later reads, the
local error list of an iCom gateway does not end a fault alone, since that
source may still report it. From the third later read without an answer on, the
local list decides alone again; the six-hourly reads go on but never hold back
the end of a fault. A source that answers at one of them takes part again like
any other. A rate limit reads it right after its pause, and an explicit
answer such as 403 or 404 keeps the 24-hour pause. The gateway's `runtime` in
the diagnostics shows `fault_sources_waiting`, `fault_sources_retry_in_seconds`,
`fault_source_reads_without_answer` and `fault_sources_counted_as_waiting`.

Baselines saved by older versions have no source evidence. Their existing
faults remain conservatively retained until reobserved, after which normal
resolution checks apply. Restarting again does not bypass this protection.
Such a fault that no source reports again for a whole day of complete reads
(at least 12), for example one that was fixed while Home Assistant was off,
then takes part in the normal two-read resolution and ends with a `resolved`
event.

### Fault sources that no longer exist

A source that was read once stays required, so a source that only fails for
a while never ends a fault. A source that is gone for good, for example the
error list of a radio room device that was removed or replaced, would then
keep every fault from ending. It is no longer required when:

- it answers HTTP 404 on every read for at least 24 hours (and at least two
  reads; also across restarts), or
- a discovery in which every path got a final answer (the resource or a
  client error such as 404) no longer finds it, neither as a resource nor as
  a fault source of the discovered components.

A lasting refusal (HTTP 403) of a component's fault source, a heat source's
`activefailure` or a device's error list, counts like 404: a run of 403 or
404 answers for at least 24 hours (and at least two reads) retires it. A 403 of the system's own list (`/notifications`), a 5xx
answer, a timeout or a discovery that ended early or with such an answer
never counts. Any successful read of the source
ends a run of 404 answers. When a source is no longer required, Home
Assistant shows a repair notice and the log has a warning. Faults that only
this source reported then end after the next two complete reads with a
normal `resolved` event. If the device is still installed, its error list
counts again as soon as the system reports it again. The notice can be
ignored and disappears after the next restart. Diagnostics show the counts
under `fault_sources` (`required`, `not_found`, `removed`,
`unverified_faults`).

PointT did not provide an appliance timestamp in the verified K40 fault case.
In that situation `first_seen` and `observed_at` mean when Home Assistant first
saw the notification. The event reports `time_source:
home_assistant_observed` and does not invent an appliance start or end time.

## Automation examples

Replace the example entity IDs with those created on your system.

### Notify whenever the system enters a fault state

```yaml
automation:
  - alias: "Heating system fault"
    triggers:
      - trigger: state
        entity_id: binary_sensor.heating_system_fault
        from: "off"
        to: "on"
    actions:
      - action: notify.notify
        data:
          title: "Heating system fault"
          message: >-
            {{ state_attr('binary_sensor.heating_system_fault', 'summary')
               or 'Open Home Assistant and the appliance display for details.' }}
```

### React to each newly observed notification

```yaml
automation:
  - alias: "New heating notification"
    triggers:
      - trigger: state
        entity_id: event.heating_system_notifications
        # Not when the entity returns from unavailable or unknown, for example
        # after a restart: that shows the last event again, not a new one.
        not_from:
          - unavailable
          - unknown
    conditions:
      - condition: template
        value_template: >-
          {{ trigger.to_state.attributes.event_type == 'appeared' }}
    actions:
      - action: notify.notify
        data:
          title: "New heating notification"
          message: >-
            {{ trigger.to_state.attributes.summary }}
            {% if trigger.to_state.attributes.code %}
            (code {{ trigger.to_state.attributes.code }})
            {% endif %}
```

### Push a maintenance message

Maintenance messages (for example a numeric class 17 to 20, or 18 and 20 on
a room controller) do not turn on System fault. To get them on the phone, filter the events by severity:

```yaml
automation:
  - alias: "Heating maintenance due"
    triggers:
      - trigger: state
        entity_id: event.heating_system_notifications
        not_from:
          - unavailable
          - unknown
    conditions:
      - condition: template
        value_template: >-
          {{ trigger.to_state.attributes.event_type == 'appeared'
             and trigger.to_state.attributes.severity == 'maintenance' }}
    actions:
      - action: notify.notify
        data:
          title: "Heating maintenance"
          message: >-
            {{ trigger.to_state.attributes.summary }}
            {% if trigger.to_state.attributes.code %}
            (code {{ trigger.to_state.attributes.code }})
            {% endif %}
```

## Unsupported installations

The aggregate entities remain unavailable if the gateway exposes no readable
current-notification resource. Other heating entities continue to work.
Optional resources that have never been read successfully and return HTTP 403
or 404 are skipped and retried only after their 24-hour capability pause or a
rediscovery. Previously discovered current-notification resources that return
404 remain eligible for their next regular poll and recover on a valid read;
see [fault sources that no longer exist](#fault-sources-that-no-longer-exist).
Historical failure lists are capability-probed at startup but are not polled
repeatedly because no history entity currently consumes them.

Known code summaries are short and independently worded: for verified cases
and for codes whose meaning is documented (no manufacturer wording). Unknown codes remain visible without an invented
interpretation. For
detailed service information, use the appliance display and the official
[Bosch error-code search](https://www.bosch-homecomfort.com/de/de/wohngebaeude/service-und-support/bosch-fehlercode-suche/).

> Home Assistant does not replace a qualified technician or manufacturer
> diagnosis. Do not disconnect or modify heating equipment merely to create a
> test fault.
