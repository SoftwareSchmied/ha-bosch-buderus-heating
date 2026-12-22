# Local scheduling and resource discovery

I added a local polling service, a bounded resource inventory and resumable
discovery. These components use the existing read client and shared gateway
budget. The [managed local runtime](local-runtime.md) starts this service after
fresh local identity verification. Normal entity data routing and installation
acceptance remain separate steps.

## Scheduling and freshness

The reviewed policy assigns every one of the 264 GET templates to a class.
Live values, current operating modes and manual room setpoints use 60 seconds.
Other settings, energy values and radio diagnostics use 300 seconds. Counters
and the gateway firmware use 900 seconds, as do room-device and zone metadata
such as battery level and names; descriptive system metadata uses an hour;
static identifiers and the installation date signals use a day.
Controller signals are live values, except those that cannot show a short
event: clocks without a meaning of their own and fixed wiring use an hour;
holiday states, setpoints and limits, the damped outdoor temperature, run-time
and start counters and long-lived modes use 300 seconds
(`SIGNAL_CLASSES`; `{n}` in an entry stands for the number of a circuit,
heat pump, pump or holiday slot, so every circuit gets the class of number 1).
`SRC.CUHP.Cooling.Active` stays live because the calculated activity and the
current COP use it. A signal answer takes the gateway about ten times as long
as one of a resource path, so these classes leave room in each minute. No
signal is a paired reading, so the cap of a paired cloud reading below never
shortens these classes.
The signal directory uses 900 seconds and participates in initial discovery.
History and administration require explicit requests.
The eight domains a power limitation affects
(`/system/powerConstraints/affectedDomain/…`) are live values; each has a sensor
of its own, created disabled (see
[readings only the local access provides](entities.md#readings-only-the-local-access-provides)).
No further request is made for them.

The configured live interval accepts 60 through 900 seconds in 60-second steps.
Each periodic class uses the larger of its own interval and that setting.
Chosen [fast reads](#fast-reads-10-s) are read every 10 seconds instead.
With **Use local values for existing entities** enabled, readings that the
cloud also provides under the same documented path, except counters, are polled
at least as often as the cloud polls them: the local interval is min(local
interval, cloud interval), never below 60 seconds. The cloud interval follows
its polling profile and actual plan; until a running cloud has discovered its
readings, its shortest interval applies. See
[source selection](source-selection.md).
A controller signal whose entities are all disabled in Home Assistant is read
at most once an hour; its entities are still created. Signals with a cloud
counterpart, counters, faults and the parts of the installation date keep
their usual interval. Enabling one of the entities restores the usual interval
within seconds, without a restart: a reading already older than the usual
interval is then due at once. A signal without a registered entity (for
example before its first reading) keeps the usual interval as well.
A signal that never gets an entity is also read at most once an hour: an
identifier or other private signal, and a signal whose latest answer is free
text without declared values or a structure. The same exceptions apply, and a
signal whose two possible forms are still undecided, or that any entity
shows, keeps its usual interval. When a later answer gives it an entity, the
usual interval applies again. The diagnostics count both kinds
(`signals_read_hourly_unused` and `signals_read_hourly_without_entity`).
A value becomes late after one target interval plus a grace of a tenth of the
interval, at least 10 seconds, and expires after three intervals. The grace
covers a slightly later start or a slower answer of the next read, so a value
read on time never shows as late. Actual request intervals and age are
separately available. An overloaded queue never extends validity. A missing
identity, a refused token, a changed certificate or an unavailable access make
a value unavailable earlier. A pause of the access does not: it only slows the
requests, and values read before stay available until they expire; so does
the fault list read before, within its own maximum age (#168; see
[faults](faults.md#local-error-list)). Freshness continues to advance
independently.

The reads run in two tracks. The gateway answers controller signals
(`/signals/{signalId}` and the signal list `/signals`) one after the other
and about ten times as slowly as other readings, which it answers alongside a
signal. The **signal track** reads the signals, the **data point track**
everything else. Each track runs one read at a time, and at most two reads
run at once. While the signal track has no work (no signal read runs and no
regular, explicit or search read of a signal is due), the data point track
may use its slot for a second data point read; the spacing of the data point
track still holds between all its starts. A signal that becomes due while
both slots read data points starts no further data point and takes the next
slot that becomes free. Never two signal reads run at once.

Each track has its own scheduling wheel with four regular slots, one discovery
slot and four further regular slots; the tenth slot goes to the search as
well. Explicit reads (a read again after a change, at most eight reads, each
operation within 120 seconds) come first in their track. Empty slots go to
other eligible work. Regular requests follow oldest due time. New search
candidates come only in the data point track; the signal list it finds on the
way is read in the signal track, and the search slice (64 reads, then a pause)
is shared by both tracks. Each canonical request can be in flight only once,
including when explicit callers are waiting for a regular request. Missed
intervals do not create additional queued copies.

The shared gateway budget spaces the starts of each track by at least 100 ms,
measured from the start of a read. The scheduler starts up to one read per
track in a pass and waits exactly until the due work and the spacing of a track
allow its next start; work that is already due starts as soon as the spacing
of its track has passed. It also leaves the final three seconds of each
60-second section for already started work. Under ideal response times this
allows at most 570 starts per track and section. Setup operations hold both
tracks and can reduce available capacity. Independent gateways use stable
initial offsets between zero and five seconds. Cloud intervals are unchanged.

A latency brake protects slower gateways. It follows the gateway time of a
read: from sending the request headers until the response headers arrive.
Setting up the connection (address check, certificate inspection, a new TCP
and TLS connection), reading and decoding the body and other work of Home
Assistant are not part of it, so a busy Home Assistant host or the handshakes
after a fallback from kept connections do not slow the reads. The spacing of a
track is the average gateway time of its last 32 reads plus a margin of half
that average, at most 100 ms, and never less than 100 ms (also before the
first answer). So the signal track (about 360 ms on a K40/MX400) runs at about
460 ms and the data point track (about 30 ms) at 100 ms; an average of 80 ms
gives 120 ms, 200 ms gives 300 ms and 600 ms gives 700 ms. One slow answer
widens the spacing of its track at once. After a timeout on a new connection
or a server error (5xx) the spacing of both tracks doubles for five minutes.
It is never more than one second. A timeout on a kept connection is most likely a
connection the gateway dropped; it only counts for the fallback from kept
connections. A gateway that asks for a pause (429 or 503 with Retry-After), a
connection failure and the fallback keep their own pauses and take
precedence; a pause holds both tracks, the brake only widens the spacing
between starts. The diagnostics report the spacing and the brake under
`start_spacing`, the load of each track under `read_load` (also the six
sensors *Local access – …*, see
[entities](entities.md#local-access-load-of-the-read-tracks)), and the phases
of the reads under `response_phases`.

The load of a track is a planning figure: the share of the time the track can
use that its regular plan needs, in whole percent and not capped. The plan
needs its read starts per minute times the time one read occupies the track:
the current spacing (brake included) or, when longer, the average time its
last 32 reads took end to end (from their start until their result was
handled by Home Assistant). The signal track can use the 57 seconds of a
minute in which reads start. The data point track can use them as well and,
because it may borrow the slot of the idle signal track, half of the time the
plan of the signal track leaves free (none before the signal track has
finished a read). Only half, because signals keep priority: a borrowed read
starts only while no signal is due and can still hold the slot when one
becomes due. Its spacing holds between all its starts, borrowed or not, so its
starts alone never count for more than its own 57 seconds. By calculation, the
reference plant (K40/MX400, 57 signal reads a minute at 360 ms, 50 data point
reads at 31 ms) uses about 46 % of the signal track and 9 % of the data point
track, about 92 % and 18 % while the brake is active; with the end-to-end
times of a typical Home Assistant host about 62 % and 21 % (simulated). Above 100 %
the plan of a track no longer fits into the time it can use and its readings arrive later
than their interval. Below 100 % single values can still come a few seconds
later than their interval while the latency brake is active, because it
doubles the spacing of both tracks. In my simulation of my plant with the
brake active all the time, the signal track was at about 91 % and the live
signals came at most about 7 s late; when single signal reads hung now and
then on new connections, at most about 30 s, always long before they expire.

The next read of a resource is due one interval after the previous read
started, so the time a read takes does not lengthen every interval. A deferred
read stays due and starts again after the spacing. A failed read waits for its
next interval and is never repeated at once, except after a timeout: a known
resource is then read once more as soon as the spacing (and a pause of the
access, if any) allows, so a single timeout does not let its value expire.
Every further timeout in a row waits for the next interval. A known resource
without a usable value, after a restart or after an invalid answer, is asked
again after 30, 60, 120 and 300 seconds, never later than its interval, before
its interval applies again. One failed first read after a restart therefore
never keeps the signals away for 15 minutes or a static value for a day.

The service owns its read tasks and a separate expiry timer. Waiting for a
response, a gateway pause or a checkpoint does not keep old observations fresh.
Closing cancels owned work and waits for cleanup. Cancelling a close waiter does
not cancel cleanup. Current identity must be confirmed explicitly before reads;
old generations, authentication failures and certificate changes stop supply.

### Radio devices in turn

The live readings of the radio room devices (`/devices/{deviceId}/…` of the
live class: room temperature, humidity, valve modulation and power, current
setpoint, mode, radio connection state and errors) are read in turn (#131).
At most five devices are read per minute, so each device is read every
⌈N/5⌉ minutes and never less often than every five minutes; with more than 25
devices more are read per minute (⌈N/5⌉). The devices are counted from their
confirmed readings and ordered by device ID. Each device has a minute within
the round, counted from the start of the polling plan, so its turn starts
with a section; all its live readings are due at the start of that minute and
are read together. A new device joins the minute with the fewest devices, a
removed one leaves the others in their minutes. A longer period (the
configured interval, or hourly while no entity shows the reading) spreads the
devices over that period the same way; a paired cloud reading read in turn
keeps the local one as frequent, never more often than the round. After a
start every known reading is read once at once, as before, then each device
in its minute. A failed read waits for the next turn of its device (a first
timeout is repeated at once, as for every reading), and the freshness counts
the round as the interval, so a missed turn never makes the reading expire.
The battery, the signal and the other slower device values keep their
classes, and a server error of a path that never gave a value keeps its steps
of 15 minutes, one hour and then daily. [Fast reads](#fast-reads-10-s) never
include a radio device. The diagnostics of the local access report
`radio_rotation` with `devices`, `devices_per_minute` and `round_seconds`
(`null` while the access is not running). Checked with a simulated clock and
synthetic answers.

## Fast reads (10 s)

A K40/MX400 local access can read up to ten chosen values every 10 seconds
instead of at their usual interval (**Configure → Connections →** the local
access **→ Fast reads (10 s)**). It is off by default; an iCom access does not
offer it. Only live readings of the data point track can be chosen: no
controller signal (`/signals/…`), no device path (`/devices/…`) and no path
with a query. The dialog offers only enabled entities that show the local
value of exactly one such reading: a reading only the local access provides,
or a reading the cloud also provides when **Use local values for existing
entities** is on (except counters). Each reading is offered once: by its local
entity, by its cloud entity only without an enabled local one. A reading is
offered and read fast only once the gateway has answered it in this run. A
saved reading stays chosen until it is removed in the dialog, also while the
gateway has not answered it since the start or does not give it right now:
the page lists it as not read right now, saving keeps it, and it is read every
10 seconds again once the gateway gives it.

The proposal takes only readings with an enabled entity that shows the local
value, so a value whose entity is disabled by default (such as the compressor
speed) is proposed only after it was enabled. For a heat pump the dialog
proposes, as far as the plant has them: the electrical power of the
compressor, the modulation, the compressor speed, the
refrigerant circuit status, the status and the electrical power of the
auxiliary heater, the supply and return temperature, the flow temperature of
the auxiliary heater and the condenser supply temperature (T0, TC0, TC1 and
TC3). For a hybrid system it adds the burner status after the refrigerant
circuit status; as the proposal holds at most ten values, the burner status
then takes the place of the condenser supply temperature (TC3) when the plant
has all the others. For a boiler it proposes the modulation, the flame status
and the supply and return temperature. Places left free are filled, in this
order, with the volume flow, the speed of the primary pump, the hot gas
temperature, the fan speed of the outdoor unit and the air inlet temperature
(TL2). Until something is saved, the proposal is worked out anew each time the
page opens. The page notes how many readings the access has not asked for yet
since its start, and, while **Use local values for existing entities** is off,
how many more readings it would offer.

The 10 seconds replace the usual interval of these readings: the configured
live interval and the cap of a paired cloud reading do not apply to them.
Their freshness keeps the usual interval, so a value becomes late and expires
as without fast reads. The dialog shows the load of the data point track with
the chosen values: each fast reading adds 6 − 60 / (usual interval) read starts
per minute to the plan of the track (5 for a 60-second reading), and the load
is worked out as above. From 80 % a confirmation is needed; above 100 % the
choice is refused. While the access does not run, the load cannot be worked
out: the page says so and saves the choice without this check. A changed
choice takes effect without a restart of the access.

The fast reads fall back to the usual interval on their own, and return to
10 seconds when the reason has passed:

- while the latency brake is active;
- while the access pauses, and for 60 seconds after the pause;
- for 60 seconds after a deferred read, a 429 or a server error (5xx);
- while the load of the data point track with the fast reads would be above
  100 %, checked every 10 seconds; they fall back for the load only after
  three checks in a row above 100 %, so a single peak of the estimate does not
  stop them. Once fallen back for the load, they return only after at least
  5 minutes and below 90 %, so a load close to 100 % does not switch them on
  and off. A changed choice is checked anew at once.

When they fall back, the next read of each fast value moves to its usual
interval; when they return, the values start again spread over 10 seconds.

The menu entry **Fast reads (10 s)** shows how many values are read every 10
seconds, that none is while it is on (for example every chosen entity is
disabled), or why they are read at the usual interval. A stored choice this
version cannot read in full (for example written by a later version) never
stops the entry from loading: the parts it cannot use are ignored, at most ten
paths are used, the stored value stays as it is until a choice is saved, and
the diagnostics name what was ignored (`fast_reads.stored_ignored`).
Home Assistant stores every change of a value, so faster values add rows to
its database (recorder); long-term statistics are not affected. In my
simulation of my plant ten fast values added about 48 reads a minute: the data point track went from about 21 % to 43 %,
and the signals kept their intervals.

## Discovery without device inference

The candidate generator traverses the documented fixed address domains lazily.
It covers 1,172 ordinary addresses; historical and administrative addresses are
excluded. Two prioritized candidates alternate with one remaining candidate,
and address groups rotate. The 196 initial candidates cover heating circuits,
hot water, heat sources, zones, devices, solar and ventilation.

A failed early path does not exclude other paths in the same group. For example,
HC2 maxFlowTemp remains a candidate when its currentRoomSetpoint request fails.
Only a successful response promotes a resource into periodic polling. Candidate
paths and local functional groups do not create Home Assistant devices or prove
equivalence to a PointT resource.

Each search slice has at most 64 admitted attempts or ten minutes of elapsed
time, followed by a five-minute discovery pause. Deferred requests do not count
as attempts and remain pending. Other lanes can continue during the search pause.
When the fixed traversal completes, it restarts no earlier than a day later.
Negative candidates can retry inside later search slices at their own due times.
Validated new hints use the same bounded inventory and search budget.

Only a complete valid signal list updates dynamic discovery. Up to 512 unique
signals are accepted. An oversized or invalid list preserves the previous list.
Two valid lists without a previously known signal stop its polling; a returning
signal requires a fresh value before becoming available. Old unconfirmed search
records absent from the directory are pruned after a day. No entity registry
identity is deleted by this cache cleanup.

Firmware changes reconsider negative records within the normal search budget,
without resetting progress. Catalog changes revisit candidate addresses and
retain compatible cached backoffs; changed response contracts become eligible
for staged rechecking. Retired cache paths are discarded only across a catalog
revision and never become arbitrary network targets.

## Errors, storage and limits

A known path returning 403, 404, 406, 409 or invalid data becomes unavailable
immediately, retaining its last observation and timestamps. Its next regular
request can restore the same record. A timeout after HTTP starts leaves the last
value usable only within its original validity period.

New forbidden or missing paths retry after one, six and then 168 hours (a
week); a changed answer schema keeps that pause. A path that gave a value
before (#166) is never paused that long: after 403, 404 or 406 it is
retried after 30, 60, 120 and 300 seconds and then at least hourly, also when its
period is longer; after a restart such a path is read at once. A path answering 409 (its
function is switched off, for example the tariff function in the app) is no
error: it counts as unavailable and is asked again after 15 minutes, one hour
and then every six hours. An answer that is no valid JSON (for example raw
bytes inside a text) affects only that path. Invalid
responses use 15 minutes, one hour and 24 hours. A server error (HTTP 5xx) of a
path that never gave a value uses the same delays and pauses only that path,
not the access (#168): some gateways answer a path they do not support
with a server error instead of 404, for example an MX400 for the radio
readings `rfErrorCause` and `rfPairedStatus` of a paired RC120 RF. A second
server error in a row, whatever the paths, still pauses the access, and so
does every server error of a path that gave a value; a path that already
answered such a path error in this run never pauses the access again and does
not count towards two in a row, so two such paths that are due together pause
it at most once. Timeouts use five, 15, 60 minutes
and then a day. These retries still need a discovery slot. Access failures use
60, 120, 300 and then 600 seconds through the shared persistent budget, also
after a 429; a connection failure or a timeout before an answer (reason
`connection`) stays at 300 seconds from its third step on (#186). When a pause
ends, a single read probes the gateway, whatever the track; until the gateway
answered it the access still reports `paused` (with the reason of the pause
that ended), so the recovery, its log line and *Gateway reachable* follow an
answer, not the end of a pause. An answer is a successful read or any other
HTTP answer over the pinned connection (for example 404 for a path being
searched, or 400). No answer in time (also 408), an answer that broke off, a
server error, 429, 401 and 403 do not end the probe. After the probe the reads
ramp up (#186): three more reads run one at a time, so that the probe's kept
connection serves them instead of two new connections at once, and only then
do both tracks read again. A request without an answer in time (also 408) or
an answer that broke off during the ramp-up starts it again from its first
read; a failure that pauses the access ends it. The growing pause starts again
from 60 seconds only after ten successful reads in a row, the last at least
60 seconds after the probe; a single answer, also a successful read, does not
reset it. While the probe or a read of the ramp-up runs, the reads the
recordings and the system information request directly wait for it like for a
busy access.
The same holds after a pause another reader of the gateway started. When no
read is due as such a pause ends, the reading due next is read at once as that
single read, under the usual spacing of its track; the access does not
stay `paused` until a read falls due. A longer Retry-After is kept up to 24 hours (see
[cloud pauses](cloud-pauses.md)); a short or zero one does not stop the
growing pause. When both running reads fail together (an
unreachable gateway), the read that started before the pause counts as the
same failure. An unexpected problem of the local reads pauses them for 60 to
900 seconds; the same problem is logged as a warning at most once an hour.
A deliberate identity confirmation resets the access failure counter without
clearing a gateway pause; otherwise only the run of successful reads above
does.

Learned pauses of paths that never answered successfully are forgotten when the
access gets a new sign-in or changed settings, and when the gateway reports
another firmware version, also if it changed while Home Assistant was stopped.
An empty signal directory after known signals counts as no answer, not as the
removal of every signal. Signals the gateway stops listing are removed after a
day, also when they were read before, so changing signal IDs cannot fill the
record limit. At the record limit the search pauses until the next daily
rescan instead of retrying continuously.

Checkpoints contain search progress, paths, confirmed-path flags, negative
backoffs, signal membership, the last firmware version and a sign-in and
settings generation number. They contain no measurements or credentials.
The private filename includes a hash of the owner-provided scope. Writes use
atomic private JSON storage with readback, at most once per minute during normal
operation and on close. A crash can repeat work since the last checkpoint. A
restart retains saved remaining pauses conservatively; it never compares old
monotonic measurement times or restores measurements as current. Dynamic signals
need a fresh directory before polling resumes. Failed storage stops this service;
an interrupted initial load cannot overwrite the previous checkpoint.

Each service permits at most 2,048 resource records, eight pending explicit
requests and eight explicit operations. Identical operations share their result
and original deadline. An explicit operation has 120 seconds including waiting,
at most four reads and at most 1 MiB of response bodies. It does not split or
paginate automatically. Inclusive history windows are limited to seven days for
PT1H, 31 for P1D, 366 for P1M and one day for all.

Retained observations are limited to 8 MiB of represented UTF-8 JSON and 65,536
JSON value nodes. These are accounting limits, not an exact Python heap size.
Rejected content never becomes fresh. Each response keeps the existing 256 KiB,
depth and node limits. The checkpoint file is limited to 1 MiB. Results retained
by callers remain the callers' responsibility.

## Validation and managed integration

I tested growing and overloaded synthetic populations, later heating circuits,
solar paths, signal changes, queue fairness, explicit deadlines, independent
expiry, restart checkpoints, cancellation and storage failures. A loopback TLS
test connects the scheduler to the actual local read client. A separate memory
test fills the inventory with large schema-valid decoded responses and measures
the traced allocation peak. These tests do not certify real gateway capacity.

The managed runtime publishes resource availability and validates the native
setup flow with running local data supply. Synthetic checks do not replace real
installation acceptance. No real appliance request, installation or release is
part of this change.

See [shared local budgets](local-budget.md), [local HTTPS reads](local-read-client.md)
and the [resource catalog](local-api-resources.md).
