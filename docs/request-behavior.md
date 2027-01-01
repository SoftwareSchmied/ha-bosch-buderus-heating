# Request behavior and recovery

[Connection recovery](connection-recovery.md) covers cancelled token-refresh
waiters, OAuth request limits and reauthentication.

This document describes how the integration reads data and recovers from
failed reads. Nonessential startup data is read so that it disrupts little,
and repeat reads are kept low. This does not change the configured heating
settings or the normal polling intervals for operating values.

## Start-counter recovery

I keep discovered start counters in the slow group, including while their
current schema or value is unusable. I also restore exact registered counter
paths during bounded discovery. Failed optional probes do not become regular
polls; recovery is limited to registered counters and explicitly referenced
leaves that discovery attempted.

The existing profile controls timing: 15 or 30 minutes. These paths share the
discovery budget and normal batching, authentication and backoff handling.
Recovering an omitted path can add requests, so unchanged intervals do not
imply unchanged request counts. The
[start counter page](start-counters.md#recovery-and-request-cost) describes the
request cost, 404 and 403 handling, and remaining limitations.

## Supplementary startup data

| Data or action | Behavior |
| --- | --- |
| `/gateway/thirdPartyLicenseInformation` | This exact endpoint is never requested. If encountered, diagnostics record that it was omitted. Other `/gateway` paths are unaffected. |
| `/devices/{reported-id}/productName` | Read in the supplementary phase. After a valid read-only scalar response, keep the value until the integration is loaded again. Retain existing sensor IDs and user preferences. |
| `/heatSources/numberOfRefrigerantCircuitsInstalled` | The same successful-once policy as for the product name, with validation of type, unit and a finite whole-number count from 0 through 65535. |
| `/gateway/tosAccepted`, `/system/dateTime`, `/gateway/wifi/mac`, `/devices/{reported-id}/inclusionTime`, `/devices/{reported-id}/sgtin` | Defer these reviewed leaves until functional discovery finishes. Cache valid read-only scalar responses for this load. The first three are diagnostic entities disabled by default, never written; the device values create no entity. No value is exported or stored. |
| `/gateway/test` | Never requested. |
| Other static resources, such as firmware and manufacturer information | Read through ordinary discovery, without periodic polling when classified static. The supplementary retry policy applies only to the reviewed paths above and bounded children actually referenced by their responses. |
| Functional values and controls | Discover supported resources, then poll their assigned groups with their write contracts and read-back checks. Supplementary reads cannot turn a failed functional cycle into a successful one. |

Device IDs must come from actual references, an existing curated discovery
candidate or an existing sensor in the same config entry and gateway. The
integration does not enumerate guessed device or heating-circuit numbers.
Only the listed leaf paths are deferred. Whole directories are not excluded.

## Exactly what "once" means

"Once" means **one accepted response per resource during one integration
load**, not one attempt and not once for the lifetime of the installation.
Responses without a usable value are not treated as success.

| Event | What happens to successful supplementary values and pending work |
| --- | --- |
| Normal polling, opening diagnostics or enabling debug logging | Retain the current cache. Successful supplementary reads do not repeat. |
| A temporary failure of a supplementary request | Keep that path pending. Retry later under the rules below, without restarting Home Assistant. |
| Home Assistant automatically retries an unfinished setup | Retain successful supplementary reads, pending work and the distinct-path budget when gateway selection, options and credentials are unchanged. |
| Ordinary access-token refresh | Retain the cache. Rotating tokens during the existing sign-in session does not restart metadata discovery. |
| Explicit integration reload, including reload while setup is retrying | Start a new metadata session and run discovery again. This also rereads previously successful supplementary values. |
| Reconfiguration that reloads the integration, changed selected gateways, changed options at the next setup, or replaced credentials | Start a new metadata session. Values are never reused across a changed setup. |
| Home Assistant restart | All supplementary memory is cleared. The next integration setup reads the data again. An active pause of the cloud access is kept (see [Cloud pauses](cloud-pauses.md)). |

The cache is held in memory, separately for each config entry and gateway.
No supplementary cache file is written. The rate-limit pause of the cloud
access is kept separately across integration reloads, automatic setup retries
and Home Assistant restarts. Removing the entry clears its pause; restarting
Home Assistant clears only the supplementary memory. Reloading or restarting is
therefore not a way to bypass an active cloud rate limit.

## Startup order and time budgets

1. Discover functional resources for **every selected gateway**. Reported
   references take priority over heating-circuit core paths, which in turn
   precede other optional candidates. Existing bounded fault probes remain.
   The mode and setpoint leaves of each side a ConnectKey zone lists are
   read right after the zone directories. A leaf the cloud refuses on one
   radio device is not requested again for devices that list exactly the
   same children (see
   [zone controls](zone-controls.md#discovery-on-large-zone-controllers)).
2. Give supplementary reads a **single 30-second budget for the whole entry**,
   starting only after that functional work. This is not a 30-second limit on
   total setup time and is not 30 seconds per gateway or per path.
3. Take at most 30 paths in each supplementary batch. Cycle through gateways
   while time remains. Several batches may run in this initial phase.
4. When time runs out, defer unsent work until at least the next minute and
   finish setup with the usable functional resources. An unsent path gets
   `budget_wait`, with no invented HTTP attempt or failed request.

Core discovery and supplementary requests share the limit of **512 distinct
requested paths per gateway and metadata session**. The later search for
parts missing at start (see below) is charged to the same limit. Reference
depth is limited
to eight, with roots at depth zero. The supplementary queue also holds at most
512 paths. These bounds survive automatic setup retries. Retrying an already
requested path does not consume another distinct-path slot. A `resource_limit`
or `depth_limit` result is a safety stop for this session, not an ordinary
temporary failure that will be retried indefinitely.

When the start-up discovery has used up the 512 paths, optional probes and
the direct reads below refused or incomplete containers may go on with an
**allowance of their own of at most 400 paths**, outside the 512 and not
charged to the later search for missing parts. A directory read from the
allowance has its children read from it too. Other advertised references and
catalog paths never use it; when only those are left, the discovery stops
at `resource_limit`. The allowance follows the same rules as every
discovery read: batches of at most 30 paths, the same pauses after 403 and
404 answers, the cloud pauses and the rate limit. A discovery that stays
within the 512 paths never uses it. The diagnostics show the allowance
(`extra_probe_limit`), its use (`extra_probes_requested`) and, after a
`resource_limit`, which limit ended the discovery (`resource_limit_scope`:
`shared_budget` or `extra_allowance`). The search for missing parts after the
start does not get this allowance.

A refused directory below `/heatSources` or `/system`
that is no circuit (for example `/heatSources/compressor`,
`/heatSources/additionalHeater` or `/system/powerConstraints`, answered with
HTTP 403 or 406) does not hide its readings: the cloud answers them one by
one. I read the readings the local access names below such a directory, and a
few more the cloud offers there (the modulation of the auxiliary heater and
the control type, low-loss header temperature and outdoor unit pressure of a
hybrid system), once per discovery, at most 128 per discovery, after every
other path, as optional reads. This includes the status and the report of the
system's software update below `/system/update` (refused on many plants);
the report is shown only as a summary without the gateway ID and without the
update logs (see [entities](entities.md)). Two readings whose directory the cloud often does not
list (the electric power of the auxiliary heater and the fallback operation
of a hybrid system) are read the same way on every plant with
`/heatSources`. A 403 or 404 answer leaves nothing and raises no notice; it
counts as an answer, so the tree is not taken as incomplete for it. A timeout
or server error for one of these readings while the cloud answers counts as
missing without a single read of its own, and a request for them that fails
as a whole ends only these last reads; what the discovery found stays. The
readings such a failed request (a timeout, a server error or a rate limit)
left unread, and those still waiting behind it, are searched again on the
schedule of the search for missing parts (after 5, 15 and 60 minutes, then
less often, for at most a day, with the usual log warning); a 403 or 404
answer, or another answer about the reading itself (such as 406), then ends
their search, and the log names such readings as refused or not there
instead of found again. As in the regular poll, a 401 of the single reading
and no answer in time (408, 499) count as no answer: the search goes on. Otherwise none of them is read again while
running; the next discovery (a restart, a firmware change or a requested
search) reads them once more. A directory
that answers 404 gets no such reads. A reading that answered once and is
missing at a later start is searched again like every previously known part
(with the usual log warning). On my plant this means up to 32 more reads per
discovery, in one or two batches of their own, and none while running unless
a reading answers. Whether the cloud answers these readings on a real
installation is not yet confirmed.

A refused heating circuit (or its `cooling` directory) also has four further
readings among its known children: the target supply
temperature, the heating flow setpoint, the short name of the supply
temperature and the humidity sync of the cooling. They cost reads only when a
circuit is refused and no readable sibling circuit lists its children. On a
room controller the night tariff below `/system/energyTariff` (on/off, start,
end, price) is read also when the cloud refuses that directory, once per
discovery, like when the directory answers.

On a room controller, the setting leaves of the listed radio devices are read
last and have a limit of their own of 192 paths, outside the 512. The first
leaf of every device comes first, then the second, so a limit drops the least
important leaves of all devices. A room controller answers HTTP 500 for a
leaf it does not have; for optional probes and zone detail leaves I take such
an answer in a batch as "missing" without a single read of its own.

## Targeted reads

Some areas of a plant are not listed by the gateway, or their container
refuses the read, although the component list (`/system/info`) or a reported
value shows them. After every other path of the start-up discovery (and of a
discovery after a firmware change, a requested search or a start from the
inventory), I read a few known paths of such an area, by fixed rules:

| Rule | Shown by | Read |
|---|---|---|
| R1 hybrid | the first heat source is a boiler and the outdoor status of the hybrid control is `CONNECTED`, or a hybrid manager at place 83 (type 248 or 16); never with the outdoor status `NOT_CONNECTED`; the system type `eHybrid` (a heat pump with an additional heater) does not count | defrost state, starts and energy counters of `hs2`, `/heatSources/systemPressureRange`, `/heatSources/actualHeatDemand` |
| R2 pool | a component at place 17, `/pool` not readable | `/pool/enabled`, `currentTemp`, `setpointTemp`, `additionalHeater/poolMode` |
| R3 ventilation | a component at place 81, `/ventilation` not readable or without `zone1` | nine values of `/ventilation/zone1` |
| R4 solar | a component at place 48, `/solarCircuits` not readable or without `sc1` | six values of `/solarCircuits/sc1` (with the solar tank temperature) |
| R5 hot water | a heat source or heating circuit is listed, the hot water list names no circuit (empty, refused or missing) | `/dhwCircuits/dhw1/operationMode` and `dhw2/operationMode`; a circuit that answers is then read like a refused circuit |
| R6 cascade | the system type `heatpump_cascade` with 2 or more refrigerant circuits | refrigerant status, compressor speed, starts and working time of each `hs1` to `hsN` the gateway does not list, at most up to `hs6` (a larger cascade reads its first six, evidence `capped_at:6`) |

- Only components whose place or role in the [component table](system-components.md)
  has a basis other than a name count. Remote controls (places 56 to 59)
  and mixing modules lead to no read.
- A path is read only when the discovery has neither read nor planned it,
  at most once per discovery, never one of the paths the integration never
  reads, and at most 48 paths per discovery (the read policy
  `module_probe_limit` in the diagnostics marks any beyond that). They are
  optional reads: they come after every other path in batches of their own,
  so no other read changes its batch, and they may use the allowance beyond
  the 512 paths.
- Nothing is read on iCom gateways, room controllers and water softeners,
  and nothing in the search for missing parts after the start.
- The number of refrigerant circuits is read once after the discovery; R6
  uses the value read last (or the one the inventory keeps), so on a new
  plant it applies from the next discovery on.
- An error of a targeted read (HTTP 5xx, 429, 428, a timeout) never ends the
  discovery and keeps every reading it found: ten single reads in a row
  that answer HTTP 5xx, a rate limit or a timeout end only the targeted
  reads, and a 428 answer raises no repair. The targeted reads a failed
  request left unread are searched again like the late reads below refused
  directories (see above); the rules themselves are not evaluated again. A rate limit pauses the cloud
  access as any 429 does, so the updates within that pause fail as usual;
  the fault sources that are read right after the discovery and were held
  back by the pause are read in the first update after it.
- An unexpected error in the rules of the targeted reads ends only them
  (`inactive_reason` `error` in the diagnostics); the discovery goes on as
  without them.
- A path that answers becomes an entity like any discovered path; an
  unknown path stays a diagnostic. The results of the last run are kept for
  the diagnostics only and never skip a read.
- `/system/info` is read in the first batch, right after the roots, so the
  components are known early, also when `/system` itself cannot be listed.
  Every other path keeps its batch. A server error (HTTP 5xx) of
  `/system/info` counts as missing (read policy
  `optional_5xx_assumed_missing`) and, like a tariff leaf of an iCom gateway,
  neither counts towards a series of server errors nor ends the discovery.

On my own K40 no rule applies: the same paths are read, each as often and in
the same batches; only `/system/info` moves to the first batch. Tested with
synthetic plants and the cloud capture of my own K40. Not yet confirmed on a
real hybrid system without a listed heat pump (#138), a hot water circuit
without a list (#131), a cascade, or ventilation, pool and solar found
through their place.

## Recovery after startup

Recovery uses existing coordinator wake-ups. It does not add a separate timer
or request another gateway listing. In both polling profiles, coordinators
wake approximately once a minute, but only due groups issue normal requests.

After a gateway's normal work, supplementary recovery may run if that cycle
did not fail. A gateway whose preceding update is still unsuccessful does not
use an empty wake-up to declare itself healthy. Healthy gateways with pending
work take turns, and older due paths precede paths that have just failed.

There is at most **one recovery batch of 30 paths per config entry per minute**,
across its gateways. Each recovery batch has a 30-second deadline. This is a
ceiling, not a promise of one request every minute. When no path is due, there
is no supplementary request. Normal operating reads take priority and can
postpone recovery. Missed deadlines do not cause a burst of catch-up batches.

| Supplementary result | Recovery and effect on setup/entities |
| --- | --- |
| Valid read-only scalar with the reviewed schema | Cache it with the actual read time. Stop periodic reads for the rest of this load. |
| Timeout, connection/service failure, malformed response, missing requested item or unusable value, including an empty HTTP 200 | Keep the affected paths pending. The delay after successive failures is **60, 120, 300, 900, then 1800 seconds**. Further failures keep the 1800-second delay; there is no lifetime attempt limit. |
| HTTP 403, 404 or 406 for an advertised metadata sensor or an existing registered metadata sensor | Retain it as expected and retry no earlier than **1800 seconds** later. After the fifth such answer it counts as unsupported until the next discovery, so a replaced device is not read every 30 minutes for good. These local errors do not fail the complete integration. |
| HTTP 403, 404 or 406 for diagnostic-only data or an unconfirmed optional candidate | Mark it unsupported for this load. Do not keep requesting an unsupported informational path. A new explicit discovery can reconsider it. |
| HTTP 406 for every path of a batch of at least three paths, none with data, the others answering a server error or no answer in time (408, 499) | A short refusal of the whole gateway, not an answer about the single paths: keep every path pending with the delays above, like a server error. Nothing is marked unsupported at once; each such answer counts towards the five answers, so paths the gateway keeps refusing together are given up after the fifth one until the next discovery. |
| HTTP 429, including a rate-limited item inside a successful bulk envelope | Respect the pause of the cloud access before any further PointT read. Use `Retry-After` where supplied, at least 60 seconds and at most 24 hours; otherwise pause for 300 seconds. Per-path deadlines still apply afterward. |
| An expired access token that can be refreshed | Keep the existing single token refresh and repeat the PointT request once. This is distinct from a transport retry. |
| A 401 for a single item inside an accepted bulk request | Treat it like the regular poll does: a temporary failure of that path only, retried with the delays above. The request itself was accepted with the current token, so no new sign-in is requested. |
| Authentication of the request still fails | End the metadata session and let Home Assistant request reauthentication. Do not hide an invalid sign-in as an optional-data problem. |
| Cancellation or expiry of the batch deadline | Release the recovery reservation. Attempted paths remain pending with the appropriate cancellation/timeout result. Cancellation is not counted as HTTP success. |
| A reviewed leaf unexpectedly contains references or is writable | Route the confirmed resource through normal catalog handling. Follow only actual references within allowed roots and the shared bounds. Do not freeze a writable control as static metadata. |
| Reply for another gateway, an unrequested path or a different resource path | Do not store it as the requested value. Leave the missing/invalid requested data eligible for recovery. |

Retry delays start when the failure is recorded. An actual retry occurs on the
next eligible wake-up after the deadline, subject to healthy functional work,
gateway rotation, batch capacity and rate limits. The integration does not
promise recovery at an exact wall-clock second. If the first five failures
finish at the earliest possible times, the waits before the next attempts are
1, 2, 5, 15 and 30 minutes, not all measured from the original failure.

Supplementary reads use one logical batch call with **no immediate individual
GET fallback and no automatic retry for network/5xx errors**. A recoverable 401
may still cause the token refresh described above. Consequently, a logical
batch can have two actual PointT HTTP attempts. Normal discovery and normal
polling retain their existing bounded retry and fallback rules; disabling
those retries is specific to supplementary reads.

In discovery, as in normal polling, an HTTP 5xx or other status answer to one
individual fallback read stays local to that path, and discovery continues
with the remaining paths. A timeout or network failure without any answer, a
sign-in failure or a rate limit still ends the discovery at once. Three
fallback reads in a row that answer HTTP 5xx end it as well, so a failing
cloud does not receive up to 30 individual reads per batch.

Some gateways answer HTTP 5xx instead of 404 for a root or an optional path
they do not have (504 for `/ventilation` or `/zones`, 500 for `/pool`). When
the bulk answer of the same batch brought resources, the cloud is answering,
and on a gateway that is not a room controller up to nine such answers in a
row do not end the discovery; the paths count as missing, and a root is
searched again as described below. Ten in a row, or three when the batch
brought no resource, end it.

## Entity continuity and limits

An already registered product-name or refrigerant-count sensor is created with
its existing identity even if its value is temporarily missing. It remains
unavailable until a valid response arrives. Recovery updates that same entity
without a restart and preserves its custom name and enable/disable choice.
A newly recovered supported resource can add its entity during normal operation.
Default-disabled sensors appear in the entity registry but remain disabled
unless the user enables them.

This is not continuous rediscovery of the entire installation. A physically
added circuit or a new path that was never reported or scheduled still needs
[rediscovery](reconfiguration.md). The one exception is a part that an earlier
start discovered and that is missing now: the integration searches that
subtree again 5, 15 and 60 minutes after the start and then every six hours
until one day has passed. A search waits for a working cycle, a rate limit
postpones it, and it is charged to the same path limit. A missing path that
answers HTTP 5xx during the search uses up that search. Only a search without
any answer, or one that the cloud ends with three 5xx answers in a row, is
postponed, at most 24 times in a row (an answered search starts the count
anew). A part that an earlier start read
(from the stored inventory) is then not given up: after the last search of
the schedule, and after 24 searches in a row without an answer, it is searched every
hour, as long as the inventory still expects it (read within the last 30
days); such an hourly search without an answer waits for the next hour, not
five minutes, and after 24 rate limits in a row it waits an hour after the
last one. From the first hour on it is also searched every hour between the
six-hour steps of the first day; those searches look only for such parts.
All missing parts go into one search, normally one bulk request; a rate
limit postpones it like every search. For one missing part this is 26
requests on the first day and then 24 a day, compared with about 1,440 bulk
requests a day of the regular polling (720 with the cloud-friendly profile).
A part no longer read within the 30
days keeps only the schedule and then ends, like a part never read. When the
gateway answers again after an outage that opened the circuit breaker (a
power cut of the plant, for example), the search for such
parts starts again with the gaps of the schedule (5, 15 and 60 minutes, then
every hour).
Found again, the part becomes available with its entities, without a reload.
A control (select, number, switch, thermostat or water heater) whose part
has been missing for more than an hour in this run is named in a repair
notice of its gateway, with the time it was first missed; the notice goes
away by itself once the control is back. The same notice names a select,
number or switch left in the registry and no longer provided whose setting the
start-up discovery got an answer about as not there (404, 403 or another
answer about the path, or such an answer for a part above it), also when the
inventory no longer expects it; no answer in time names nothing. Parts never read before (late reads
of the discovery, roots and lists searched without an inventory) keep only the
schedule: still missing after the last search, they are no longer expected at the
next start. Entities always stay in the registry. Without stored resources, a
root that ended with a temporary error is searched again on the same schedule. Other static resources outside the reviewed
list follow ordinary discovery. Previously discovered dynamic values
returning 404 recover on the next regular group read, with their
existing entities. This holds from the first read after a start as well for the
summer/winter heating limit (`suWiThreshold`, `suWiCoolingThreshold`): a
room controller answers 404 for it while the circuit's switching is `off`,
so such a 404 neither pauses the read for a day nor counts towards giving the
path up, and the value returns with the regular reading once the mode
changes. A discovery that runs while the switching is `off` cannot find the
leaf; it appears after the next rediscovery. Fault probes, other path pauses and the gateway circuit
breaker keep their own rules.

Supplementary success does not refresh an unrelated measurement's timestamp,
confirm that a heating fault has cleared, or make an unsuccessful functional
poll healthy. Stored values and unavailable states are not fabricated.

## Normal polling and request savings

| Group | Standard profile | Cloud-friendly profile |
| --- | --- | --- |
| Operating values | 60 seconds | 120 seconds |
| Notifications without an active fault | 300 seconds | 300 seconds |
| Notifications while a fault is active | 60 seconds | 120 seconds |
| Controls and energy counters | 300 seconds | 600 seconds |
| Slow values, such as operating hours | 900 seconds | 1800 seconds |
| Hourly values (iCom tariff state, lists without an entity, readings with an unexpected type or unit) | 3600 seconds | 3600 seconds |
| Successfully read supplementary metadata | No periodic requests | No periodic requests |

Starts, run times and operating hours belong to the slow values and are read
all the time, also while nobody looks at them. The HomeCom Easy app refreshes
these counters every minute, but only while its view of them is open; a read
every minute in the background would be a constant load on the cloud. The
lists of rooms and radio devices (`/devices/list`, `/zones/list`, the
pairing whitelist and the zone configuration) never become entities and are
read hourly: a new room or radio device can show up to an hour later than in
the app, while the values themselves keep their own rates.

### Radio devices read in turn

The readings of single radio room devices of a K30/K40 gateway (room
thermostats and valves such as the RT10RF, below `/devices/{device}/`) are not
all read with the operating values every minute (#131). At most five devices
are read per minute, in turn, so each device is read every ⌈N/5⌉ minutes:
with 13 devices every 3 minutes, with 16 every 4. No device waits longer than
five minutes; with more than 25 devices more are read per minute (⌈N/5⌉).
With the cloud-friendly profile a turn comes every two minutes with up to ten
devices, and each device is read again after four minutes at most. All
readings of a device that are read in turn come in the same batch.

| Radio devices | Devices per minute | Each device every |
| ---: | ---: | ---: |
| 3 | 3 | 1 minute |
| 13 | 5 | 3 minutes |
| 16 | 4 | 4 minutes |
| 30 | 6 | 5 minutes |

The order follows the device IDs. A new device joins the turn with the fewest
devices and a removed one leaves the others where they are; only a changed
round length plans all devices again, evenly. The first cycle after a start
reads every device (the discovery), then the turns start evenly. A device with
a missing reading, or with one that expired without an explicit answer (after
an outage), is read in the next cycle outside its turn. An explicit refresh
(the "Update entity" action) reads every device, and a confirmed change of a
device reads its readings about five seconds later. The zone readings (room
temperature, setpoints and mode of a zone) keep the minute, the fault lists of
the devices and their slower values (battery, signal, firmware) keep their own
groups. The validity limit of these readings follows the round of their
device (see [validity of readings](reading-validity.md)), so a missed turn
never ends them. Writes are not changed. With 13 devices the device readings
need 520 instead of 1,560 path reads an hour. The `/devices` of an iCom
gateway (the devices on its bus) and the radio devices of a room controller
(read with the slow values anyway) are not affected. The local access reads
the live readings of its radio devices in turn the same way (see
[local polling](local-polling.md#radio-devices-in-turn)). The diagnostics show
the count of devices, the devices per minute and the round length
(`radio_rotation`). Checked with simulated cloud answers; with a real gateway
it is expected, untested.

A control whose entities are all disabled in Home Assistant is polled with the
slow values instead (900 or 1800 seconds). Controls that the climate, hot water,
holiday and calendar entities read keep the control group. Enabling an entity
moves its control back to the control group within seconds, without a restart;
a cloud value older than the control interval is then read at once. A reading
that is also shown from the local access keeps the slower of the two rates.

With a single heat source and no hint of a hybrid system or a boiler, the
heat source's own counters of heating and hot water
(`/heatSources/{hs}/emon/chConsumption`, `dhwConsumption`) count what the
gateway's counters of the same mode count and get no entity (see
[entities](entities.md)). As long as no calculation needs them either, they
are not read at all. A calculation needs them with a burner share (the
performance factors, the hot water charges and the environmental energy then
count the heat pump's own counters) and for the environmental energy of a
gateway counter that reports no compressor and heater part of its own. When
that changes, they are read at once and stay read until the integration is
loaded again. On a K30/K40 with one heat pump this saves 24 path reads an hour
(12 in the cloud-friendly profile); they were read in the batches sent anyway.
The heat source's total (`totalConsumption`) is read as before.

The coordinator wakes every minute. A
wake-up in which nothing is due, nothing is requested (also not by another
system of the same account), the cloud is usable and every reading stays the
same does not recalculate every entity. Only the entities whose state
changes with the clock alone look again in that minute: holiday active (of
the system and of each circuit), next holiday, the holiday and room
controller event calendars, the optimised tariff hour, the current level of a
room controller hot water program and the calculated COP (start phase and low
COP time), as well as the defrost and hot water charge tracking. Time
programs keep their own minute timer, and the expiry of a reading keeps its
own timer as well. Every other cycle, a pause, an outage, a failed cycle and
new local readings update all entities. This saves about every
second update pass in the cloud-friendly profile, and the passes of the
cloud wake-ups while values are shown from the local access (their cloud
copies are read every 15 minutes only). An iCom system without a cloud
account keeps updating all entities every minute.

New readings of the local access of a K30/K40 gateway update the entities at
most once every five seconds (#150).
The local access publishes after every single read; the first new reading
after a quiet spell still updates at once, readings that follow within five
seconds are collected and update together when the five seconds have passed,
none is left out. A change of the fault list, of the option *local values*,
of the local access itself, of whether the cloud can be used, or of a change
you made (a setting, its confirmation and the local read-back after it)
updates every entity at once. A reading that disappears and comes back while such an update waits is
not shown as missing in between. The diagnostics count the readings that
waited and the combined updates (`update_load`). The
same applies to a plant shown from its local readings alone
(the local plant view without a usable cloud); a changed fault list updates
it at once. An iCom system read in full through its local access updates
with its own polling cycles and never per reading.

Five live values are operating values even when the system
reports them as writable: the active heat source of a hybrid system
(`/heatSources/hybrid/activeHeatSource`), the fan level, air quality and
humidity of a ventilation zone (`exhaustFanLevel`, `maxIndoorAirQuality`,
`maxRelativeHumidity`) and an active power limitation
(`/system/powerLimitation/active`). They are read every minute (every two
minutes in the cloud-friendly profile) instead of every 15 or 30 minutes,
usually in the batch that is sent anyway. The power limitation reminder stays
a slow value, the room controller contracts keep their own groups, and a value
shown from the local access keeps the slower rate of that access.

Further read-only live measurements whose names give no
hint of a live value are operating values as well: the outlet temperature,
flow and available showers of a fresh water station (`outTemp`,
`volumeFlow`, `numberOfShowersAvailable`), the water and gas flow and the
fan speed of a hot water appliance (`/dhwCircuits/{dhw}/sensor/waterFlow`,
`gasFlow`, `fanSpeed`), the supply, return and flue gas temperatures of an
iCom system (`/system/sensors/temperatures/supply_t1`, `return`,
`chimney`), the flow temperature of the auxiliary heater
(`/heatSources/additionalHeater/flowTemp`) and the air temperatures of a
ventilation zone (`sensors/supplyTemp`, `exhaustTemp`, `extractTemp`,
`outdoorTemp`). The outdoor temperature
(`/system/sensors/temperatures/outdoor_t1`) stays a slow value. On an iCom
gateway a temperature reported without a unit is grouped like the same
temperature in °C, so its room and supply temperatures keep the minute
group instead of the hourly one.

The condenser outlet temperature of a heat pump
(`/heatSources/{hs}/supplyFlowCondenserTemp`, TC3) is read every minute as
well (every two minutes in the cloud-friendly profile): it is the supply of
the calculated primary circuit spread and is read with the return (and TC1
where the cloud offers it). This holds for the TC3 of every heat source, also
in a cascade. It joins the minute batch that is sent anyway; on my K40 (the
reference plant of the polling tests) it needs no extra bulk request, only 60
path reads an hour in the minute batch instead of 4 at a 15-minute rate. A
minute batch that is already full (30 paths) can need one more request a
minute. Like every minute value, the condenser outlet sensor shows unavailable
after about three minutes of a cloud outage. With the local access next to the
cloud, TC3 shown from the local access keeps the slower cloud rate of such
readings (every 15 minutes).

The firmware update list of a cloud gateway is one extra request about ten
minutes after the start and then every six hours, at most four a day per
gateway; a gateway the list refuses or does not name is read once a day. It is
sent once, without a retry, and waits like every request while the cloud
access is paused.

Due functional groups share batches of up to 30 paths. Group scheduling permits
one second of timer-rounding tolerance; retry deadlines and rate-limit pauses
are not shortened by that tolerance. Normal writes retain metadata validation
and read-back confirmation and are never blindly retried.

Every change of a setting, including hot water, pool and climate, first
reads that setting live from the gateway and
checks value, limits, options and the in use, available and writable flags
against that reading. If the live reading fails or differs, nothing is sent.
That is one additional read per write unless the write already reads fresh.

A cloud read (a single read or a batch) waits up to 60 seconds for its
answer, because slow but successful answers of almost 30 seconds occur. A
write request keeps 30
seconds: its read-back tells whether a slow write took effect. Inside a write
(its fresh reads and read-backs) every request gets 30 seconds, and at most the
time the write has left. What a change only sets off for later (the next
regular cycle, the follow-up read a few seconds after it) reads with the 60
seconds of a read again. A follow-up read that gets no answer (a server
error, a timeout, no connection) is no outage of the gateway: no entity
becomes unavailable, the reading is not read again in the same cycle, and its
value comes with its next regular reading; until then the last value stays
within its validity limit. This applies to every reading read again after a
confirmed write, to the reading after a write whose outcome stays open, and
to the cycle after a change of an air conditioner. A refusal (HTTP 403), a
missing path (HTTP 404) and a rate limit keep their usual rules, and an
outage of the cloud still shows in the next regular cycle. The sign-in keeps 90 seconds. The diagnostics list
these limits under the request metrics (`timeouts_seconds`). A hanging cloud
makes a failed cycle and an outage of an iCom gateway correspondingly longer.

An HTTP 408 or 499 means that the cloud got no answer in time itself: a read
is repeated once like any timeout, a write is never sent again and its
read-back tells whether it took effect. Inside a batch, a reading answered
with 408 or 499 is read once by itself when other readings of the batch
answer. When every reading of a batch answers 408, 499 or a server error, the
gateway itself did not answer, as with a gateway timeout: no single reads
follow, the cycle fails, and the circuit breaker handles a longer outage. A
batch with a single reading, such as the fault list read by itself, is read
once more by itself instead; when that single read answers, the cycle reads
on. A reading whose single read gets no answer either waits 15 minutes, as
after a gateway timeout (504), and its last good value stays within its
validity limit. The same holds for a reading read in a batch of its own that
gets no answer (408, 499 or a server error), nor from its single read, while
other readings of the cycle answered: it is not requested again every minute.
A lasting HTTP 500 keeps its own count (see below), and the fault sources keep
their own rules (see [faults](faults.md)).

A write the cloud refuses with a client error (HTTP 400 to
499 except 401, 408, 429 and 499; for example 400, 403, 404, 409, 412 or 423)
is reported as refused instead of "not confirmed": nothing was applied, so it
is not read back, never sent again, and the value shown stays current. HTTP
412 adds the hint that a precondition is missing, such as the energy prices
for the hybrid control strategy. A rate limit (429) and a sign-in to renew
(401) keep their own messages; a timeout, 408, 499 or a server error is read
back.

A success answer to a write that cannot be read, holds no
value or another value (an empty object, or a controller that applies the
change late and echoes the old value) is read back like a timeout instead of
being reported as failed; only the read-back decides, and nothing is sent
again. A request that certainly never left (no connection could be made, or
the sign-in failed before it was sent) is reported as not sent: nothing is
read back, and the value shown stays current. A change that was sent but not
confirmed is read again with the next cycle, at most a minute later, on every
gateway.

A polling cycle lets a waiting write go first: before each of its requests (a
batch, a single read, or a repeated attempt after a timeout or a server error)
it hands the gateway to the writes waiting for it, which then read fresh, send
their one request and read back as usual, and reads on afterwards. A write
therefore waits at most for the one request that is running instead of the
whole cycle, and a running cycle does not report it as busy. The time of such
a write does not count against the cycle's 50-second budget; a cycle without a
waiting write is not affected. A reading
the cycle requested before such a write is never shown over what the write
published. A write waits at most 75 seconds for the gateway (a running read of
up to 60 seconds, another write, or a discovery or rescan, which does not give
way); after that it sends nothing and says so. A write
that has started also has an overall deadline of 60 seconds (180 seconds for a
holiday change, which may send up to five values) for its fresh reads, its
requests and the read-backs. A gateway that is read back more slowly gets
correspondingly longer, at least its read-back waits plus 30 seconds per step,
so a healthy change is never cut short. Like the app, a K30/K40 gateway (by
its reported type) reads a write back after 0.5, 1, 2, 3 and 4 seconds
(10.5 seconds in all) instead of 0.5, 1 and 2 seconds; the change is still
sent once. Overlapping changes are not
refused but run one after the other: a scene that sets three controls sends
them in turn, unless a change has waited the full 75 seconds, which reports it
as busy. One change can therefore hold its service call for at most the
75 seconds of waiting plus its own deadline, about 135 seconds with the
cloud's read-back; longer for a holiday change, a gateway that is read back
more slowly, or a call that makes two changes (extra hot water of a
combination boiler sets its duration first). With a
slow cloud it therefore does not hold the polling of its gateway and the calling
automation for minutes. Right before each request the integration checks the
time left: if it no longer covers the write timeout (30 seconds) and the
read-back waits, the request is not sent and the change is reported as busy,
so it can simply be tried again; a slow check before it thus never cuts a
request off while it is sent. A change stopped before its request went out
changes no reading. At the deadline after a request it ends as not confirmed:
the request may already have been sent, so the reading involved is no longer
shown as current until it is read again, and nothing is sent a second time.

Paths of the groups read every 5, 15 or 60 minutes are
spread over the minutes before their group's deadline where the batch of that
minute has room left, instead of all falling due together and needing extra
batches. Each path keeps its group's interval; only the minute within it
moves, and a path read early is not read again before its group's deadline.
A wake-up without a batch never gets one this way, and when no minute has room
the deadline itself is used. With the anonymized cloud inventory of a heat
pump (20 live values, 32 paths every 5 minutes, 16 every 15 minutes and 9
hourly paths) a simulated hour needs 60 batches instead of 76 without this
spreading, with the same 1,657 path reads. If a group cannot complete because
a batch with another of its paths keeps failing, a path read early (or in an
earlier, budget-limited cycle) waits at most one interval of its group and one
minute; then it is read again, so its value does not expire. The first reads
after a start or a requested discovery stay immediate.

A batch that fails as a whole beside answered ones keeps its group due. The
paths answered in that cycle are then not read again before their own group
interval has passed; only the failing batch is repeated each minute, as a
batch of its own read after the others, so its failure does not take other
readings with it. A cycle in which only that batch was read and failed is no
gateway failure, as when it failed beside the others; a cycle in which other
readings fail too is. The batch warning appears once and ends only after a
cycle in which every batch answered.

An explicit refresh, for example the "Update entity" action, reads every
group. A further explicit refresh within the shortest group interval of the
profile (60 seconds, or 120 seconds with the cloud-friendly profile) reads
only the control group, so an automation that asks every few seconds does not
read the whole plant each time.

While an entity shows the local value of a paired reading, its cloud path is
read every 15 minutes only and at once again at its normal rate when the cloud
value is shown again; see
[source selection](source-selection.md#cloud-reads-while-local-values-are-shown).

For **each** eligible product-name or installed-circuit-count path, stopping
slow polling avoids 96 scheduled path reads per day in the standard profile or
48 in the cloud-friendly profile after success. These are **path reads**, not
necessarily separate HTTP requests: several paths can share a batch.

A local HTTP test with 30 fast paths and two such metadata leaves measured one
hour of steady polling, after startup, without simulated failures:

| Profile | HTTP requests, metadata polled | HTTP requests, metadata read once | Metadata path reads polled / read once |
| --- | ---: | ---: | ---: |
| Standard | 64 | 60 | 8 / 0 |
| Cloud-friendly | 32 | 30 | 4 / 0 |

These figures cover that batch layout, not every installation. When metadata
fits into an existing batch, the benefit is fewer requested paths and smaller
responses rather than fewer HTTP requests. Separating startup metadata can
add a dedicated initial batch. Failed supplementary reads also need later
recovery requests. The test does not establish faster startup, a guaranteed
percentage reduction, or real-world uptime on a physical heating system.

### A reading that keeps answering a server error

A reading that answers a gateway timeout (HTTP 504) while other readings of
the same batch answer is paused for 15 minutes. The same
holds for a reading that answers HTTP 500 in three cycles in a row while other
readings answer: it is paused for 15 minutes and read again afterwards; its
last good value stays within its validity limit. A further HTTP 500 right after
the pause pauses it again at once; any other answer of that reading starts the
count from the beginning. Only this reading waits, the other readings keep
their cadence. A radio device reading read in turn (`/devices/{device}/…`; not
the fault lists, not the devices of an iCom gateway or a room controller)
waits 15 minutes after its first server error (HTTP 5xx) while other readings
answer, without a single read in the same cycle; the other readings of the
device keep their turn (diagnostics: `server_error_pauses` in
`radio_rotation`). Its last good value stays valid through this first pause
and the rounds after it; a reading that fails again right after the pause
expires as usual. The local
access keeps its steps of 15 minutes, one hour and then daily. When every reading of a batch fails, the gateway itself does not
answer: nothing is paused or counted then, and the circuit breaker handles the
outage. The same holds for a batch with this reading alone while no reading
answered earlier in the cycle. A new discovery (on request or after a firmware update) forgets the
count. I checked this with simulated cloud answers; with a real gateway it is
expected, untested.

The same pause applies to a reading whose answers keep
giving no readable value: its bulk item holds data that cannot be read (or
the bulk answer leaves it out) and the single read in the same cycle gives no
value either. From the third such cycle in a row it waits 15 minutes instead
of a single read in every cycle, which would cost about 1,440 extra requests a
day for one such reading. A further such answer right after the pause pauses
it again; a value ends the count. Data that cannot be read ends the reading at
once; a left-out reading keeps its value within its validity limit. The
gateway's `runtime` in the diagnostics counts these pauses as
`malformed_reading_pauses`. Checked with simulated cloud answers; with a real
gateway it is expected, untested.

A bulk answer that names the same reading twice with different content gives
no answer for it: neither entry is taken, and the reading is handled like one
the answer left out (a single read may recover it, the last good value stays
within its validity limit). Two equal entries,
also with `/resource` in front of one path, count as one answer. Checked with
simulated cloud answers.

Some gateways answer HTTP 406 for every reading of a batch for a while, mostly
right after a gateway timeout, for example for the firmware version, while the
appliance keeps working. A batch of at least three readings
in which no reading has data, every reading answers 406, a server error or no
answer in time (408, 499) and at least one answers 406 counts as such a short
refusal of the whole gateway.
It is handled like a batch in which every reading answered a server error: the
last good values stay within their validity limit, no reading is ended, paused
or marked as not supported, no single reads follow, and the circuit breaker
handles a longer outage. A 406 next to a reading with data, next to another
client error, or in a batch of fewer than three readings stays an answer for
that reading. Discovery keeps its own rules, where a refused directory is
routine. Checked with simulated cloud answers; with a real gateway it is
expected, untested.

A short wave of HTTP 404 is bridged the same way. On my plant the
gateway had no data for about five minutes once (the local access answered
HTTP 5xx, the cloud 404 for readings it had delivered a minute before). A
batch without any data in which at least three readings that still show a
good value answer 404, and every other reading answers 404, 406, a server
error or no answer in time, counts as such a wave: those readings keep their
last good values within their validity limit, are not paused and are read
again with their group. Once a value is older than its limit, its next 404
ends it, so a reading that is really gone does not stay. A 404 of a
reading without a good value, a 404 next to a reading with data or a refusal
(403), and fewer than three such readings stay answers for the reading. The
diagnostics count both kinds of waves (`answer_waves`). Checked with
simulated cloud answers.

### A reading refused for now (403)

A reading with a value that the cloud refuses (HTTP 403) is read again with
its group once; the second refusal in a row pauses it, and its entity is
unavailable meanwhile. A reading the plant gave before (in this run, or read
within the last 30 days according to the stored inventory) waits at most one
hour and is then asked again, at most once an hour, until it answers (#166).
The first answer brings its entity back and starts the count anew. The same
one-hour limit holds for a 403 or 404 of a fault list or a registered start
counter read before, whether the discovery, the later read of the fault lists
or the regular poll gets it. A path this plant never gave keeps the 24-hour
pause, so it adds no requests. A known reading that answers 404 is read
again with its group, without a pause. An iCom system read without a cloud
follows the same rules. Rate limits (429), sign-in pauses, the waves of 406
or 404 and the search for missing parts keep their own rules. The diagnostics
show the pause in `polling_pause_remaining_seconds`. Checked with
simulated cloud and gateway answers.

## iCom gateways

Gateways that report the device type `icom` (for example KM200, KM100, KM50
or MB LAN 2) pass every request on to the gateway itself. In one diagnostic I
evaluated, such a gateway answered about 40 % slower per path than a room
controller, and during an outage every request ran into the request timeout. The
cloud then answered with a rate limit after a few failed cycles. I therefore
apply a separate load profile to these gateways
only; every other gateway keeps the behaviour described above:

- **Cloud-friendly from the start:** a new cloud connection with an iCom
  gateway starts with the cloud-friendly profile. An existing connection with
  an iCom gateway is switched to it once, at the first start of 0.9.0
  or later; the log notes this once at info level, and the connection
  restarts once with the new profile. The profile can be changed in the
  options of the connection like any other profile; a choice made there is
  kept and never switched again.
- **Smaller batches after a timeout:** after a cycle with a timeout, the next
  cycle reads batches of half the size, at least 10 paths (30, 15, 10). After
  three cycles in a row in which every batch answered, the size doubles again
  step by step (10, 20, 30). A fixed batch size of 10 would double the number
  of requests in normal operation without any evidence that it helps, so the
  size goes back to 30 once the gateway answers. The fault sources stay one
  batch.
- **Growing breaker:** the breaker still opens after three failed cycles in a
  row. During one outage each further opening pauses longer: 5, 10, 20 and
  then 30 minutes at most. The first usable cycle closes it, and the next
  outage starts again at 5 minutes.
- **Longer read-back:** a write is read back after 1, 2, 3 and 4 seconds
  (10 s in all) instead of 0.5, 1 and 2 seconds. A write is still sent only
  once. The overall deadline of a write stays 60 seconds; a holiday change
  gets 280 seconds instead of 180 (up to seven steps of 10 s waits plus 30 s).
- **HTTP 428 on every main path:** the discovery runs
  again only after the growing pause (5, 15, 30, then 60 minutes), each time
  with one bulk request of 15 single readings. While single readings that
  answered are in use, one bulk request of five main paths per hour checks
  whether the cloud answers them again; only then the full discovery runs.
  See [the cloud returns no data for a gateway](setup.md#the-cloud-returns-no-data-for-a-gateway-http-428).

I tested this with simulated outages of this shape (timeouts, a rate limit
after four failed cycles, recovery). It is expected, untested on a real iCom
gateway.

## Capacity with several systems

All PointT requests of one saved cloud access share three request slots:
regular polling of every gateway, wallboxes, startup metadata, device checks,
reconnection and confirmation reads. Each gateway sends its batches one after
another and never overlaps its own cycles. If a cycle takes longer than its
interval, the next one starts later instead of running in parallel.

I measured the actual coordinator, client and slot limit against a local server
with fixed response times of 20 and 50 ms. The table scales the measured cycle
length at 50 ms, in multiples of one response time, to the average response
time of 0.56 seconds observed on a real installation and to a pessimistic 2 seconds:

| Systems × operating values | Batches per minute | Cycle at 0.56 s | Cycle at 2 s |
| --- | ---: | ---: | ---: |
| 1 × 40 | 2 | about 1.5 s | about 6 s |
| 3 × 120 | 12 | about 4 s | about 15 s |
| 5 × 256 | 45 | about 13 s | about 48 s |
| 10 × 512, the discovery maximum | 180 | about 55 s | about 200 s |

No more than three requests ran at once, and all gateways progressed evenly.
A device check issued during full load waited roughly the duration of one to
ten responses. These are synthetic measurements, not a statement about Bosch
cloud limits. Large accounts may therefore prefer the cloud-friendly profile.

Diagnostics report the longest cycle per gateway, how often a cycle exceeded
its interval and how long requests waited for a free slot.

## Energy history of room controllers

On a room controller (RRC 2.0, for example a TC100.2), the integration reads
the daily energy history and imports it as long-term statistics. This comes on
top of the regular polling. The first cycle runs 15 minutes after the start,
later cycles at most every 3 hours. A cycle sends at most 8 requests; the
shared transport may repeat one of them once after a 5xx answer or a timeout,
so a cycle makes at most 16 HTTP attempts. A first filling reads every day the
controller keeps, page by page from its oldest day, over as many cycles as it
takes. While the cloud cannot be used (sign-in, pause, rate limit, outage)
a cycle waits and is tried again after one hour; a rate limit answered to the
history pauses the whole cloud access like any other. The import position is
stored, so a restart neither reads the history again nor waits less. The
energy history is expected, untested on a real controller.

## Manual heating-circuit setpoint recovery

When a reported heating circuit is confirmed to be in Manual and its
`manualRoomSetpoint` is missing or unavailable, the coordinator can make up to
three targeted reads. It waits **3, 10 and 20 seconds in succession**, so the
earliest starts are approximately 3, 13 and 33 seconds after scheduling, plus
request and lock-wait time. These reads disable immediate transport retries;
the existing access-token refresh may still repeat an HTTP request once.

There is one series per continuous unavailability episode and at most one task
per circuit and gateway. Repeated failure polls do not renew the series. A
successful setpoint read or a confirmed departure from Manual resets the
episode. Recovery stops when the target is fresh, Manual is no longer confirmed,
the integration unloads, or a connection, service, authentication or rate-limit
error prevents further reads. Existing cloud, circuit-breaker and per-resource
pauses apply. A 429 item in a successful batch envelope also activates backoff.

After the series, a previously discovered target keeps its normal polling.
An absent startup target remains a candidate only for that reported circuit's
exact setpoint path, while Manual is confirmed. It joins the regular control
group reads every **5 minutes**, or **10 minutes** in the cloud-friendly profile.
Leaving Manual removes that provisional candidate. A successful response joins
normal catalog polling and can create supported entities using its actual
metadata. Unknown circuits and other failed optional discovery paths are not
added by this mechanism. The shared distinct-path budget still applies.

A 404 for this provisional target does not install a 24-hour absence pause.
403 pauses apply as usual. Targeted results update only the affected resource;
they do not declare a failed main cycle healthy or reset its polling timer.

The 3/10/20-second sequence and the episode limit above are integration
policy. How long a particular installation takes to expose its setpoint has not
been established. No appliance write test is claimed for this change.

## Answers that cannot be read

A cloud answer that is no JSON text, that is larger than 2 MiB, that nests
more than 64 levels deep or that holds a number that is not finite (NaN, an
infinite number or an integer too large for a float) is an invalid answer as
a whole: nothing of it is used, and the request counts as an invalid answer
in the request metrics. The answers of the sign-in service follow the same
rules; there a refresh-token lifetime too large for a float counts as not
reported.

## Diagnostics and privacy

Schema 14 distinguishes functional discovery, omitted license data and
supplementary pending/recovered reads. It includes actual attempt/success
times and earliest retry times. `requests_by_type.startup_metadata` counts
physical PointT attempts; `startup_data.logical_attempts` counts logical
resource attempts. A single 30-path batch contributes up to 30 logical resource
attempts but usually one physical HTTP request.

The diagnostic download and debug status messages use existing local state
and make no new cloud requests. Debug messages contain sanitized paths and
result categories, not raw metadata bodies. The technical-value allowlist
contains known product/manufacturer labels, strict numeric firmware/hardware
versions and the validated circuit count. Unknown product text, network
identifiers, installation timestamps, current operating values and credentials
are excluded. The structural inventory exporter also removes the allowlisted
technical values. See [Diagnostics](diagnostics.md) for field names and scope.

<!-- site:en -->

## In short

"Once" means: once **successfully per load of the integration**. On a Home
Assistant restart or a deliberate reload, these additional data are read
again. An automatic new setup attempt keeps additional data that were already
read successfully, as long as the configuration and sign-in are unchanged.

If a part of the system that an earlier start already read is missing after a
start (for example a control after a power cut), the integration looks for it
after 5, 15 and 60 minutes and then every hour, as long as it was read in the
last 30 days, and again at short intervals after an outage of the gateway. All
missing parts go into one shared search; for one missing part that is 24
requests a day. When it answers again, its entities appear without a reload.
If a control is missing for more than an hour, a repair notice names it with
the time since when it has been missing; the notice disappears by itself when
it is back. If the gateway briefly answers 404 for many known values (it
briefly had no data), the last values stay within their validity limit, as
with a wave of 406; after that a value ends. If the cloud blocks a value the
system has already delivered twice in a row (403), the integration asks for it
again after at most one hour, then at most hourly, until it comes back. A path
the system has never delivered keeps waiting a day.

Temporarily missing additional data are loaded later without a restart.
Existing sensors keep their identity and become available again after a
successful read. After failures the waiting times rise from 1 to 2, 5, 15 and
30 minutes and then stay at 30 minutes. A value that was answered five times
as not present (403, 404 or 406) is not read again until the next discovery.
Cloud blocking times and regular system polling take precedence. Unsupported
pure additional paths and safety limits are explicitly excluded from this
continued retrying.

Every change of a setting, including hot water, pool and climate, first
reads the setting live from the gateway and
checks value, limits, options and the flags "in use", "available" and
"writable" against this reading. If the live reading fails or differs,
nothing is sent. That is one additional read per write, unless the write
reads fresh anyway.

A read request to the cloud (single request or batch)
waits up to 60 seconds for the answer; slow but successful answers of almost
30 seconds occur. A write request keeps 30 seconds; the read-back clarifies
whether it took effect. Within a write (fresh check, read-back) each request
gets 30 seconds, at most the remaining time of the write. What a write only
triggers for later (the next regular cycle, the follow-up read a few seconds
after) reads again with the 60 seconds of a read request. If such a follow-up
read gets no answer, that is no outage: nothing becomes unavailable, and the
value comes with the next regular reading. The sign-in keeps
90 seconds. A running polling cycle lets a waiting write go first before each
of its requests and then reads on; a write therefore waits at most for the
request currently running instead of the whole cycle. A cycle without a
waiting write is not affected. A write waits at most 75 seconds for the
gateway and otherwise sends nothing. A started write also has an overall
deadline of 60 seconds (holiday changes with up to five values 180 seconds)
for the fresh check, the requests and the read-back. For a gateway with longer
read-back times it extends to at least these waiting times plus 30 seconds per
step. Directly before each request the integration checks the remaining time:
if it is no longer enough for the request time (30 seconds) and the read-back,
nothing is sent and the write is reported as busy, so it can simply be
repeated. An abort before the request changes no value. If the deadline
expires after a request, the write counts as unconfirmed; the affected value
no longer counts as current until the next read, and nothing is sent a second
time. Such a value is read again with the next cycle on every gateway, at most
one minute later. Overlapping changes are not rejected but run one after the
other (unless a change has waited the full 75 seconds; then it is reported as
busy); a change can therefore block its service call at most for the 75
seconds of waiting plus its own deadline, with the cloud's read-back about 135
seconds; longer for a holiday change, a gateway that reads back more slowly or
a call with two changes (extra hot water of a combi boiler sets the duration
first). A success answer without a readable value or with a different value is
read back like a timeout. A request that certainly did not go out (no
connection, or the sign-in failed before) is reported as not sent; the value
shown stays current.

The readings of single radio room devices (room thermostats and valves) are
read in turn: at most five devices a minute, each device every ⌈N/5⌉ minutes
and never less often than every five minutes (13 devices: every 3 minutes).
All readings of a device come together; the zone readings stay every minute.
The first cycle after a start reads every device, a missing or expired
reading is read in the next cycle outside its turn, and a server error of a
radio device reading pauses it for 15 minutes without a repeat in the same
cycle.

A value that answers HTTP 500 in three cycles in a row while other values
answer pauses for 15 minutes, as with HTTP 504.
Only this value waits; if all values of a batch answer with errors, nothing
is paused, and neither when it stood alone in a batch and no value answered
earlier in the cycle. HTTP 408 or 499 means that the cloud itself got no
answer: such a value of a batch is read once on its own when other values of
the batch answer. If all values of a batch answer with 408, 499 or a server
error, the gateway itself did not answer: no single requests follow, the
cycle counts as failed, and the circuit breaker takes over the longer outage.
A batch with only one value, such as the fault list read on its own, is
instead read once more on its own; if this request answers, the cycle reads
on. If the single request gets no answer either, the value waits 15 minutes
as after a gateway timeout (504); its last valid value stays within its
validity. This also applies to a value alone in a batch that gets no answer
(408, 499 or a server error), not even with the single request, while other
values of the cycle answer: it is not asked again every minute. A persistent
HTTP 500 keeps its own count, and the fault sources have their own rules.
A value whose answers deliver no readable value in three
cycles in a row (unreadable data in the batch or left out of the batch, and
the single request delivers no value either) also waits 15 minutes instead of
being asked on its own in every cycle; a valid value ends the count
(diagnostics: `malformed_reading_pauses`). The fault sources are read every
minute only with a real fault (fault, critical, unknown), every two minutes
with the cloud-friendly profile; maintenance, warning and info messages alone
do not change the 5 minutes.

If in a batch with at least three values all values answer with HTTP 406, a
server error or no answer in time (408, 499) (at least one with 406, none
with data), this counts as a brief refusal of the whole
gateway, usually directly after a timeout. The last valid values stay within
their validity, no value is ended, paused or noted as unsupported; additional
data also stay pending for now. Each such answer still counts toward the five
answers after which a missing value counts as unsupported until the next
search.

An answer of the cloud that is no JSON text, is larger than 2 MiB, is nested
more than 64 levels deep or contains a non-finite number (NaN, an infinite
number or an integer too large for a float) is invalid as a whole: none of it
is used, and the request counts as an invalid answer in the request metrics.
The same applies to the answers of the sign-in service; there a refresh-token
lifetime that is too large counts as not reported.

The integration avoids repeated metadata requests and does not let
unimportant additional requests abort a working setup. New, previously
unknown parts of the system need a new discovery.

For iCom gateways (device type `icom`) a load profile of its own applies; all
other gateways are not affected: a new cloud connection with
an iCom gateway starts with the cloud-friendly profile. The integration
switches an existing connection with an iCom gateway to it once at the first
start from 0.9.0 on; the log notes this once at info level, and the
connection restarts once for it. The profile can be changed in the options;
a choice made there is kept and never switched again. After a cycle
with a timeout, the next cycle reads batches half as large, at least 10 paths;
after three error-free cycles in a row the size doubles step by step back
to 30. During an outage the circuit breaker pauses 5, 10, 20 and at most 30
minutes and starts again at 5 minutes after the first usable cycle. Writes
are read back after 1, 2, 3 and 4 seconds; the overall deadline of a holiday
change there is 280 instead of 180 seconds. I checked this with simulated
outages; on a real iCom gateway it is expected, but untested. If the cloud
refuses all main paths with 428, the discovery runs again
only after the growing pause (5, 15, 30, then 60 minutes), each time with one
batch request for 15 single values. As long as answering single values are in
use, a batch request with five main paths checks once an hour whether the
cloud answers them again; only then does the full discovery run.

For a missing manual heating circuit setpoint there are in addition at most
three targeted requests per continuous outage. The waiting times of 3, 10 and
20 seconds follow one another. Further failed polls start no new series.
After the attempts, the regular polling rhythm takes over. A setpoint missing
at the start is checked further only on the heating circuit actually reported
and with confirmed manual mode. A successful answer can add the control
without a restart. Existing 403 pauses and cloud blocking times are kept.

A wake-up every minute in which nothing is due, nothing is requested (not
even by another system of the same account), the cloud is usable and all
values stay the same does not recalculate all entities. In
that minute only the entities that change with the clock alone look again:
holiday active (system and circuits), next holiday, the holiday and event
calendars, the optimised tariff hour, the current level of a hot water program
on the room controller and the calculated performance factor (start phase,
time with a low performance factor) as well as the defrost and hot water
charge detection. Time programs keep their own minute timer, the expiry of a
value its own timer. Every other cycle, a pause, an outage, a failed cycle and
new local values update all entities.

## Open Web API

The paragraphs above describe the app account. A system that uses the Open
Web API follows rules of its own, because all programs with a key of their own
on the same gateway share its daily requests:

- **Daily requests:** the specification of the manufacturer names 1,000
  requests per gateway in 24 hours, shared with the other programs with an
  Open Web API key on the same gateway. The integration plans with at most
  60 % of them when the Open Web API supplies the values and 25 % when the
  local access supplies them. When few requests are left (for example because
  other programs use many), the values come less often for a while: with less
  than 30 % left the main values every second time, a refresh reads only the
  settings, recordings wait and the discovery reads its core only; with less
  than 15 % left the main values every third time (with the local access none
  through the Open Web API) and the settings at most once an hour (a setpoint
  missing after a change of the mode then also comes with the next reading of
  the settings); with less than 5 % left no reading until requests are free
  again. The usual intervals come back by themselves once 5 % more than the
  threshold is free. Separately, a large system gets longer intervals when it
  starts: in steps of five minutes up to four times the table, the hourly
  containers first, then the slow values, then the main values, until the plan
  fits its share.
- **Polling:** with the Open Web API alone, the main values about every 15
  minutes and the slower values and settings about every 60 minutes
  (**Cloud-friendly**: 30 and 120 minutes). With the local access, the values
  come from the local access and the settings of the Open Web API about every
  30 minutes (**Cloud-friendly**: 60 minutes). A refresh you start yourself
  takes the place of the next regular reading. Recordings are read once a
  day, after 01:20.
- **After a failure:** no immediate repeat and no follow-up reads of single
  values. Instead, one probe asks for the failed values after about 2 and 5
  minutes; then the regular polling continues. While the values are
  unavailable, each cycle asks for one single value until the gateway answers
  again.
- **Changes:** each change sends one request (PUT) and is read back after
  about 3 and 10 seconds; it is never sent again on its own. A setting is
  blocked only when the gateway reports that it has no changes left; then the
  control says **next change from** and the time.
- **Pause:** when the gateway answers with a pause (HTTP 429), the integration
  sends no further request until the time it names and then continues by
  itself. This pause belongs to the Open Web API access and is separate from
  the pause of the app account.

Limits and common problems:
[Open Web API](open-web-api.md#open-web-api-limits-renewing-the-key-common-problems).

<!-- site:de -->

## Kurz erklärt

„Einmalig“ heißt: einmal **erfolgreich pro Laden der Integration**. Bei einem
Home-Assistant-Neustart oder bewussten Neuladen werden diese Zusatzdaten erneut
gelesen. Ein automatischer neuer Einrichtungsversuch behält bereits erfolgreich
gelesene Zusatzdaten, sofern die Konfiguration und Anmeldung unverändert sind.

Fehlt nach einem Start ein Teil der Anlage, den ein früherer Start schon
gelesen hat (zum Beispiel ein Bedienelement nach einem Stromausfall), sucht
die Integration ihn nach 5, 15 und 60 Minuten und danach jede Stunde, solange er
in den letzten 30 Tagen gelesen wurde, und nach einem Ausfall des Gateways
wieder in kurzen Abständen. Alle fehlenden Teile gehen in eine gemeinsame
Suche; für ein fehlendes Teil sind das 24 Anfragen am Tag. Antwortet er
wieder, entstehen seine Entitäten ohne Neuladen. Fehlt ein Bedienelement
länger als eine Stunde, nennt ein Reparaturhinweis es mit dem Zeitpunkt, seit
dem es fehlt; der Hinweis verschwindet von selbst, wenn es zurück ist.
Antwortet das Gateway kurz für viele bekannte Werte mit 404 (es hatte kurz
keine Daten), bleiben die letzten Werte innerhalb ihrer Gültigkeitsgrenze
stehen, wie bei einer Welle von 406; danach endet ein Wert.
Sperrt die Cloud einen Wert, den die Anlage schon geliefert hat, zweimal in
Folge (403), fragt die Integration ihn nach höchstens einer Stunde
wieder ab, danach höchstens stündlich, bis er wieder
kommt. Ein Pfad, den die Anlage nie geliefert hat, wartet weiter einen Tag.

Die Werte einzelner Funk-Raumgeräte eines K30/K40-Gateways (Raumthermostate
und Ventile wie RT10RF) werden nicht mehr alle jede Minute gelesen: Jede Minute
kommen höchstens fünf Geräte dran, reihum, jedes Gerät also alle ⌈N/5⌉
Minuten (13 Geräte: alle 3 Minuten, 16: alle 4). Kein Gerät wartet länger als
fünf Minuten; bei mehr als 25 Geräten steigt die Zahl pro Minute auf ⌈N/5⌉. Im
cloudschonenden Profil sind es alle zwei Minuten bis zu zehn Geräte, jedes
Gerät kommt spätestens nach vier Minuten wieder. Die Werte eines Geräts kommen
zusammen, die Reihenfolge folgt den Geräte-IDs, und ein neues oder entferntes
Gerät verschiebt die anderen nicht, solange die Rundenlänge gleich bleibt. Der erste Zyklus nach dem Start liest alle
Geräte; ein fehlender oder abgelaufener Wert (nach einem Ausfall) wird im
nächsten Zyklus außer der Reihe gelesen, eine ausdrückliche Aktualisierung
liest alle Geräte, und eine bestätigte Änderung eines Geräts liest es etwa
fünf Sekunden später. Die Zonenwerte (Raumtemperatur, Sollwerte, Modus) bleiben
bei einer Minute, Fehlerlisten und langsame Gerätewerte behalten ihren Takt.
Die Gültigkeitsgrenze folgt der Runde des Geräts. Ein Serverfehler (5xx) eines
Funkgeräte-Werts wird nicht im selben Zyklus wiederholt; der Wert pausiert
15 Minuten, sein letzter Wert bleibt dabei gültig. Der lokale Zugang liest die Live-Werte seiner Funkgeräte genauso
reihum; die schnellen 10-s-Lesungen schließen Funkgeräte weiter aus.

Starts, Laufzeiten und Betriebsstunden werden alle 15 Minuten gelesen (30 im
cloudschonenden Profil), und zwar dauernd, auch wenn niemand sie ansieht. Die
App HomeCom Easy frischt diese Zähler jede Minute auf, aber nur, solange ihre
Ansicht offen ist; ein minütliches Lesen im Hintergrund wäre eine Dauerlast
für die Cloud. Die Listen der Räume und Funkgeräte werden nie Entitäten und
stündlich gelesen: Ein neuer Raum oder ein neues Funkgerät kann bis zu einer
Stunde später erscheinen als in der App; die Werte selbst behalten ihren
eigenen Takt.

Bei nur einem Wärmeerzeuger ohne Hinweis auf eine Hybridanlage oder einen
Kessel zählen die eigenen Zähler des Wärmeerzeugers für Heizung und Warmwasser
(`/heatSources/{hs}/emon/chConsumption`, `dhwConsumption`) dasselbe wie die
Zähler des Gateways und bekommen keine Entität. Solange auch keine Berechnung
sie braucht, werden sie gar nicht gelesen. Eine Berechnung braucht sie bei
einem Brenneranteil (Leistungszahlen, Warmwasserladungen und Umweltenergie
zählen dann mit den eigenen Zählern der Wärmepumpe) und für die Umweltenergie
eines Gateway-Zählers ohne eigenen Kompressor- und Zuheizeranteil. Ändert sich
das, werden sie sofort gelesen und bis zum nächsten Laden der Integration
weiter. Bei einer K30/K40 mit einer Wärmepumpe spart das 24 Pfadabrufe pro
Stunde (12 im Cloud-schonenden Profil); sie liefen in den ohnehin gesendeten
Paketen mit. Die Gesamtsumme des Wärmeerzeugers (`totalConsumption`) wird
weiter gelesen.

Vorübergehend fehlende Zusatzdaten werden ohne Neustart nachgeladen. Bestehende
Sensoren behalten ihre Identität und werden nach erfolgreichem Lesen wieder
verfügbar. Die Wartezeiten steigen nach Fehlern von 1 auf 2, 5, 15 und 30 Minuten
und bleiben danach bei 30 Minuten. Ein Wert, der fünfmal als nicht vorhanden
(403, 404 oder 406) beantwortet wurde, wird bis zur nächsten Discovery nicht
mehr gelesen. Cloud-Sperrzeiten und reguläre Anlagenabfragen
haben Vorrang. Nicht unterstützte reine Zusatzpfade und Sicherheitsgrenzen sind
ausdrücklich von dieser fortgesetzten Wiederholung ausgenommen.

Jede Änderung einer Einstellung, auch für Warmwasser, Pool und Klima, liest
die Einstellung zuerst live vom Gateway und prüft
Wert, Grenzen, Optionen sowie die Kennzeichen „in Benutzung“, „verfügbar“ und
„schreibbar“ gegen diese Lesung. Schlägt die Live-Lesung fehl oder weicht sie
ab, wird nichts gesendet. Das ist eine zusätzliche Lesung je Schreibvorgang,
sofern der Vorgang nicht ohnehin frisch liest.

Eine Leseanfrage an die Cloud wartet (Einzelabruf oder
Paket) bis zu 60 Sekunden auf die Antwort; langsame, aber erfolgreiche
Antworten von fast 30 Sekunden kommen vor. Eine Schreibanfrage behält 30
Sekunden, das Zurücklesen klärt, ob sie gewirkt hat. Innerhalb eines
Schreibvorgangs (frische Prüfung, Zurücklesen) gelten für jede Anfrage 30
Sekunden, höchstens die verbleibende Zeit des Vorgangs. Was ein Schreibvorgang
nur für später anstößt (der nächste reguläre Zyklus, das Nachlesen wenige
Sekunden danach), liest wieder mit den 60 Sekunden einer Leseanfrage. Bekommt
ein solches Nachlesen keine Antwort (Serverfehler, Zeitüberschreitung, keine
Verbindung), ist das kein Ausfall des Gateways: Keine Entität wird
unverfügbar, der Wert wird im selben Zyklus nicht noch einmal gelesen und
kommt mit seiner nächsten regulären Lesung; bis dahin bleibt der letzte Wert
innerhalb seiner Gültigkeitsgrenze. Das gilt für jedes Nachlesen nach einem
bestätigten Schreibvorgang, für das Lesen nach einem Schreibvorgang mit
offenem Ausgang und für den Zyklus nach einer Änderung an einer Klimaanlage.
Eine Zugriffsverweigerung (HTTP 403), ein fehlender Pfad (HTTP 404) und ein
Anfragelimit behalten ihre üblichen Regeln, und ein Ausfall der Cloud zeigt
sich weiterhin im nächsten regulären Zyklus. Die
Anmeldung behält 90 Sekunden. Ein laufender Abfragezyklus lässt einem wartenden Schreibvorgang vor
jeder seiner Anfragen den Vortritt und liest danach weiter; ein
Schreibvorgang wartet so höchstens auf die gerade laufende Anfrage statt auf den
ganzen Zyklus. Ein Zyklus ohne wartenden Schreibvorgang ist davon nicht
betroffen. Ein Schreibvorgang wartet höchstens 75 Sekunden auf das Gateway
und sendet sonst nichts. Ein begonnener Schreibvorgang hat außerdem eine
Gesamtfrist von 60 Sekunden (Urlaubsänderungen mit bis zu fünf Werten 180
Sekunden) für die frische Prüfung, die Anfragen und das Zurücklesen. Bei einem
Gateway mit längeren Rücklesezeiten verlängert sie sich auf mindestens diese
Wartezeiten plus 30 Sekunden je Schritt. Wie die App liest ein K30/K40-Gateway
(nach seinem gemeldeten Typ) einen Schreibvorgang nach 0,5, 1, 2, 3 und 4
Sekunden zurück (10,5 Sekunden insgesamt) statt nach 0,5, 1 und 2 Sekunden;
die Änderung wird weiterhin einmal gesendet. Direkt vor jeder Anfrage prüft die
Integration die verbleibende Zeit: Reicht sie nicht mehr für die Anfragezeit
(30 Sekunden) und das Zurücklesen, wird nichts gesendet und der Vorgang als
belegt gemeldet, er kann also einfach wiederholt werden. Ein Abbruch vor der
Anfrage ändert keinen Wert. Läuft die Frist nach einer Anfrage ab, gilt der
Vorgang als nicht bestätigt; der betroffene Wert gilt bis zum nächsten Lesen
nicht mehr als aktuell, und nichts wird ein zweites Mal gesendet. Ein solcher
Wert wird an jedem Gateway mit dem nächsten Zyklus neu gelesen, höchstens eine
Minute später. Überlappende Änderungen werden nicht abgewiesen, sondern
nacheinander ausgeführt (außer eine Änderung hat die vollen 75 Sekunden
gewartet; dann wird sie als belegt gemeldet); eine Änderung kann ihren
Dienstaufruf also höchstens die 75 Sekunden Wartezeit plus ihre eigene Frist
blockieren, mit dem Zurücklesen der Cloud etwa 135 Sekunden; länger bei einer
Urlaubsänderung, einem langsamer zurückgelesenen Gateway oder einem Aufruf mit
zwei Änderungen (Extra-Warmwasser eines Kombikessels setzt zuerst die Dauer).
Eine Erfolgsantwort ohne lesbaren oder mit abweichendem Wert wird wie ein
Timeout zurückgelesen. Eine Anfrage, die sicher nicht abging (keine
Verbindung, oder die Anmeldung scheiterte vorher), wird als nicht gesendet
gemeldet; der angezeigte Wert bleibt aktuell.

Ein Wert, der in drei Zyklen nacheinander mit HTTP 500 antwortet, während
andere Werte antworten, pausiert 15 Minuten lang, wie bei HTTP 504. Nur dieser
Wert wartet; antworten alle Werte eines Pakets mit Fehlern, wird nichts
pausiert, und ebenso wenig, wenn er allein in einem Paket stand und kein Wert
früher im Zyklus geantwortet hat. HTTP 408 oder 499 heißt, dass die Cloud
selbst keine Antwort bekam: Ein solcher Wert eines Pakets wird einmal einzeln
gelesen, wenn andere Werte des Pakets antworten. Antworten alle Werte eines
Pakets mit 408, 499 oder einem Serverfehler, hat das Gateway selbst nicht
geantwortet: Es folgen keine Einzelabrufe, der Zyklus gilt als gescheitert,
und den längeren Ausfall übernimmt der Schutzschalter. Ein Paket mit nur einem
Wert, etwa die allein gelesene Störungsliste, wird stattdessen noch einmal
einzeln gelesen; antwortet dieser Abruf, liest der Zyklus weiter. Bekommt auch
der Einzelabruf keine Antwort, wartet der Wert wie nach einer
Gateway-Zeitüberschreitung (504) 15 Minuten; sein letzter gültiger Wert bleibt
innerhalb seiner Gültigkeit stehen. Das gilt auch für einen Wert allein in
einem Paket, der keine Antwort bekommt (408, 499 oder ein Serverfehler), auch
nicht beim Einzelabruf, während andere Werte des Zyklus antworten: Er wird
nicht jede Minute erneut abgefragt. Ein dauerhaftes HTTP 500 behält seine
eigene Zählung, und die Störungsquellen haben ihre eigenen Regeln. Auch ein
Wert wartet 15 Minuten, dessen Antworten drei Zyklen in Folge keinen lesbaren
Wert liefern (unlesbare Daten im Paket oder im Paket ausgelassen, und der
Einzelabruf liefert ebenfalls keinen Wert), statt in jedem Zyklus einzeln
abgefragt zu werden; ein gültiger Wert beendet die Zählung (Diagnose:
`malformed_reading_pauses`). Die Störungsquellen werden nur bei einer echten
Störung (Störung, kritisch, unbekannt) jede Minute gelesen, mit dem
Cloud-schonenden Profil alle zwei Minuten; Wartungs-, Warn- und Infomeldungen
allein ändern die 5 Minuten nicht.

Antworten in einem Paket mit mindestens drei Werten alle Werte mit HTTP 406,
einem Serverfehler oder ohne Antwort in der Zeit (408, 499) (mindestens einer
mit 406, keiner mit Daten), gilt das
als kurze Abweisung des ganzen Gateways, meist direkt nach
einer Zeitüberschreitung. Die letzten gültigen Werte bleiben innerhalb ihrer
Gültigkeit stehen, kein Wert wird beendet, pausiert oder als nicht unterstützt
vermerkt; auch Zusatzdaten bleiben zunächst ausstehend. Jede solche Antwort
zählt aber zu den fünf Antworten, nach denen ein fehlender Wert bis zur
nächsten Suche als nicht unterstützt gilt.

Eine Antwort der Cloud, die kein JSON-Text ist, größer als 2 MiB ist, mehr
als 64 Ebenen tief verschachtelt ist oder eine nicht endliche Zahl enthält
(NaN, eine unendliche Zahl oder eine ganze Zahl, die für eine Gleitkommazahl
zu groß ist), ist als Ganzes ungültig: Nichts davon wird verwendet, und die
Anfrage zählt in den Anfragekennzahlen als ungültige Antwort. Für die
Antworten des Anmeldedienstes gilt dasselbe; dort zählt eine zu große
Gültigkeitsdauer des Refresh-Tokens als nicht gemeldet.

Die Integration spart wiederholte Metadatenabrufe und lässt unwichtige
Zusatzabfragen die funktionierende Einrichtung nicht abbrechen. Neue,
bisher unbekannte Anlagenbestandteile benötigen eine neue Discovery.

Für iCom-Gateways (Gerätetyp `icom`) gilt ein eigenes
Lastprofil, alle anderen Gateways sind nicht betroffen: Eine neue
Cloud-Verbindung mit einem iCom-Gateway beginnt mit dem Cloud-schonenden
Profil. Eine bestehende Verbindung mit einem iCom-Gateway stellt die
Integration beim ersten Start ab 0.9.0 einmalig darauf um; das Log
vermerkt das einmal auf Info-Ebene, und die Verbindung startet dafür einmal
neu. Das Profil lässt sich in den Optionen ändern; eine dort
getroffene Wahl bleibt erhalten und wird nie wieder umgestellt. Nach einem Zyklus
mit Zeitüberschreitung liest der nächste Zyklus halb so große Pakete,
mindestens 10 Pfade; nach drei fehlerfreien Zyklen in Folge verdoppelt sich
die Größe schrittweise wieder bis 30. Der Schutzschalter pausiert während
eines Ausfalls 5, 10, 20 und höchstens 30 Minuten und beginnt nach dem ersten
brauchbaren Zyklus wieder bei 5 Minuten. Schreibvorgänge werden nach 1, 2, 3
und 4 Sekunden zurückgelesen; die Gesamtfrist einer Urlaubsänderung beträgt
dort 280 statt 180 Sekunden. Ich habe das mit simulierten Ausfällen geprüft;
an einem echten iCom-Gateway ist es erwartet, aber ungetestet. Lehnt die
Cloud alle Hauptpfade mit 428 ab, läuft die Erkennung erst
nach der wachsenden Pause (5, 15, 30, dann 60 Minuten) erneut, jeweils mit
einer Sammelanfrage für 15 einzelne Werte. Solange antwortende Einzelwerte in
Gebrauch sind, prüft eine Sammelanfrage mit fünf Hauptpfaden pro Stunde, ob
die Cloud sie wieder beantwortet; erst dann läuft die volle Erkennung.

Für einen fehlenden manuellen Heizkreis-Sollwert gibt es zusätzlich höchstens
drei gezielte Abrufe pro zusammenhängendem Ausfall. Die Wartezeiten von 3, 10
und 20 Sekunden folgen aufeinander. Weitere Fehler-Polls starten keine neue
Serie. Nach den Versuchen greift der reguläre Abfragerhythmus. Ein beim Start
fehlender Sollwert wird dabei nur am tatsächlich gemeldeten Heizkreis und bei
bestätigtem Handbetrieb weitergeprüft. Eine erfolgreiche Antwort kann das
Bedienelement ohne Neustart ergänzen. Vorhandene 403-Pausen und Cloud-Sperrzeiten
bleiben erhalten.

Ein minütliches Aufwachen, bei dem nichts fällig ist, nichts angefragt wird
(auch nicht von einer anderen Anlage desselben Kontos), die Cloud nutzbar ist
und alle Werte gleich bleiben, berechnet nicht alle Entitäten neu. In dieser
Minute schauen nur die Entitäten erneut, die sich allein mit der Uhr ändern:
Urlaub aktiv (Anlage und Kreise), nächster Urlaub, die Urlaubs- und
Ereigniskalender, die optimierte Tarifstunde, die aktuelle Stufe eines
Warmwasserprogramms am Raumregler und die berechnete Leistungszahl
(Startphase, Zeit mit niedriger Leistungszahl) sowie die Abtau- und
Warmwasserladungserkennung. Zeitprogramme behalten ihren eigenen Minutentimer,
der Ablauf eines Werts seinen eigenen Timer. Jeder andere Zyklus, eine Pause,
ein Ausfall, ein gescheiterter Zyklus und neue lokale Werte aktualisieren alle
Entitäten.

## Open Web API

Die Abschnitte oben beschreiben das App-Konto. Eine Anlage mit der Open Web
API folgt eigenen Regeln, weil alle Programme mit eigenem Schlüssel am selben
Gateway dessen Anfragen des Tages teilen:

- **Anfragen des Tages:** Die Spezifikation des Herstellers nennt 1.000
  Anfragen je Gateway in 24 Stunden, geteilt mit den anderen Programmen mit
  eigenem Open-Web-API-Schlüssel am selben Gateway. Die Integration plant mit
  höchstens 60 % davon, wenn die Open Web API die Werte liefert, und mit 25 %,
  wenn der lokale Zugang sie liefert. Sind nur noch wenige Anfragen frei (etwa
  weil andere Programme viel verbrauchen), kommen die Werte zeitweise seltener:
  unter 30 % frei die Hauptwerte jedes zweite Mal, eine Aktualisierung liest
  nur die Einstellungen, Aufzeichnungen warten und die Entdeckung liest nur
  ihren Kern; unter 15 % frei die Hauptwerte jedes dritte Mal (mit lokalem
  Zugang keine über die Open Web API) und die Einstellungen höchstens einmal in
  der Stunde (ein nach einem Wechsel der Betriebsart fehlender Sollwert kommt
  dann ebenfalls mit der nächsten Lesung der Einstellungen); unter 5 % frei
  keine Lesung, bis wieder Anfragen frei sind. Der gewohnte Takt kommt von
  selbst zurück, sobald 5 % mehr als die Schwelle frei sind. Davon getrennt bekommt eine große Anlage beim Start längere Abstände:
  in Schritten von fünf Minuten bis zum Vierfachen der Tabelle, zuerst die
  stündlichen Container, dann die langsamen Werte, dann die Hauptwerte, bis der
  Plan in ihren Anteil passt.
- **Abfragetakt:** Mit der Open Web API allein kommen die Hauptwerte etwa alle
  15 Minuten, langsame Werte und Einstellungen etwa alle 60 Minuten
  (**Cloud-schonend**: 30 und 120 Minuten). Mit dem lokalen Zugang kommen die
  Werte vom lokalen Zugang und die Einstellungen der Open Web API etwa alle 30
  Minuten (**Cloud-schonend**: 60 Minuten). Eine selbst gestartete
  Aktualisierung ersetzt die nächste Abfrage. Aufzeichnungen werden einmal am
  Tag gelesen, nach 01:20 Uhr.
- **Nach einem Fehlschlag:** keine sofortige Wiederholung und keine
  Folgelesungen einzelner Werte. Stattdessen fragt nach etwa 2 und 5 Minuten
  je eine Probe die fehlgeschlagenen Werte ab; danach gilt wieder der
  Abfragetakt. Solange die Werte nicht verfügbar sind, fragt jeder Zyklus nur
  einen einzelnen Wert, bis das Gateway wieder antwortet.
- **Änderungen:** Jede Änderung sendet eine Anfrage (PUT) und wird nach etwa 3
  und 10 Sekunden nachgelesen; sie wird nie von selbst wiederholt. Gesperrt
  wird eine Einstellung erst, wenn das Gateway meldet, dass für sie keine
  Änderung übrig ist; dann zeigt das Bedienelement **nächste Änderung ab** und
  die Uhrzeit.
- **Pause:** Antwortet das Gateway mit einer Pause (HTTP 429), sendet die
  Integration bis zur genannten Zeit keine weitere Anfrage und macht danach
  von selbst weiter. Diese Pause gehört zum Open-Web-API-Zugang und ist von
  der Pause des App-Kontos getrennt.

Grenzen und Fehlerbilder:
[Open Web API](open-web-api.de.md#open-web-api-grenzen-schlüssel-erneuern-fehlerbilder).
