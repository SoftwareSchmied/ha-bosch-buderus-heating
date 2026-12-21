# Plant recordings

The heat pump records its own values per hour, per day and per month: heat
produced, compressor and electric heater electricity per mode (total,
heating, hot water, cooling, pool), starts, working time, the outdoor
temperature and the supply temperature. Gas and hybrid systems may also
record burner, solar and ventilation values. The integration reads these
recordings and

- shows **period entities** for yesterday, the previous month, the previous
  year, the current month and the current year, and
- can **import the hourly values into the long-term statistics** of Home
  Assistant (off by default, see [Import](#import-into-the-statistics)).

Tested on a real installation: the read-only answers of the local data port
and of the cloud (both forms, values and offsets) were compared with each
other and with the counters on a real heat pump. Expected, untested on a real
installation: the hourly reads over days, the switch between local and cloud,
the import into the statistics, the change of summer time (first change on
28 March 2027) and every recording of gas, hybrid, solar, pool and
ventilation systems.

## Where the values come from

1. **Local data port** (preferred): with a set-up local access. After every
   start of Home Assistant each recording is read once with its whole
   history (about ten days of hours, the days since recording began and the
   months). A recording the local access reports as busy is asked again
   twice within the same run, so all period entities exist after the first
   run. Afterwards, every hour at minute 20, the hours of the last two days
   are read again, but only for the recordings something needs: those of
   enabled period entities and, for the performance factors, the nine energy
   recordings; with the import switched on every recording. With the default
   entities that is about nine reads per hour on a typical heat pump (about
   20 with the import on, about 21 with all recording entities enabled). A
   recording that was not read for more than a day and a half is read with
   its whole history once it is needed again.
   About five minutes after the start, the needed recordings are read once
   more (unless the hourly run comes sooner): a past hour only counts after
   two reads with the same value, so yesterday is shown then instead of
   after the next hourly run. Entities added after a run get their values
   right away from what was already read. A run with nothing to read
   locally (for example only a *(calculated)* entity enabled) never falls
   back to the cloud while the local access answers.
2. **Cloud**: only when the local access is missing or does not answer, and
   only for the nine energy recordings (heat, compressor and heater for
   total, heating and hot water). Most installations have no local access,
   so these reads are kept low and spread over hours:
   - the start run reads yesterday once per recording (to find them), with
     no second run five minutes later;
   - every hour yesterday until it is confirmed (then like an older day at
     most twice a day), only for the recordings something needs;
   - today only for an enabled *current month* or *current year* entity or
     with the import on;
   - the history (older months, years and, with the import, older days)
     at most four intervals per hourly run, never in the start run and not
     for the rest of the day after a rate limit;
   - at most 24 reads per run. With the default entities and the
     performance factors that is about nine reads in the start run, about
     a dozen in the first hourly runs and a few per hour afterwards, well
     below the regular reads of the integration.

   Without a working local access the cloud is asked as well for further
   recordings of the local data port's list where the plant shows what they
   belong to: the burner and the boiler's own electricity (total, heating
   and hot water) on a plant with the energy monitoring and a boiler (a
   burner part in the counters, a hybrid system, or the plant kind
   `boiler` or `hybrid`), the cooling, pool, solar and ventilation
   recordings and the outdoor and supply temperature where the plant shows
   the matching reading, and the room temperature of each heating circuit
   and the temperature of each hot water circuit the plant shows (these
   two are read through the local data port as well). Never for an iCom
   gateway. Energy is read before temperatures within the reads of a run;
   one of these recordings that answers 404 is looked for again once a day.
   Their period entities are created disabled (the boiler's total
   electricity follows the rule of the total electricity). Expected,
   untested on a real installation.

   The cloud's pauses and rate limits apply as for every other read; a
   pause or a rate limit during a run ends it. Reading the recordings of a
   whole period at once (`query=all&sampleRate=all`) was refused (403) for
   a real account, so the integration reads one day, month or year per
   request.
3. **Counters of the integration**: where neither recording has a value,
   the period entities use the change of the integration's own counter
   entity over the period (from Home Assistant's long-term statistics).
   A heat counter falls by the heat a defrost takes back, so a period with
   defrosts and no heat produced (hot water on a day without a charge) can
   show slightly less than 0 kWh; this way the values of all periods add up
   to the change of the counter.

The recordings are read only for a plant that offers a reading they belong
to: an energy counter collection, the starts or working time of the heat
source, or the refrigerant circuit or compressor of a heat pump. A room
controller that only shows a heat source's modulation gets no requests and no
period entities (`waiting` is `no_heat_source_anchor` in the diagnostics).

A recording that answers 404 is tried again once a day; one that answers 403
is not tried again before the next start. A recording in an unknown unit is
not used. An energy recording that names no unit at all (none, empty or
blanks only) is taken as kWh and shows `unit_assumed: kWh` in the
diagnostics; a recording an earlier version left out for a missing unit is
asked again once. The [plausibility bound](#plausibility-bound) still
discards a recording in Wh sent without a unit. The gas of a WDDW2 water
heater is never taken without a unit; the solar yield of an iCom gateway
without a unit is taken as W (a thousandth of kW), within the same
plausibility bound. A recording whose reads fail (another error, an answer that is no
recording, a server error of the local data port) is tried again once a day
(locally after two failures in a row when it answered before; what was read
stays) and never holds up the others; a cloud recording that fails while
the others answer is left out for three hours. A local answer in which no
slot is a valid value (every slot is no pair of numbers) is such a failed
read too, not a recording: its state is `invalid`, a warning names the
recording once, and it is also read again once after every start, as an
update may have fixed the reading. A local answer in which more than half
of the slots are not valid is still taken with its valid slots, but a
warning names the recording once per start and the diagnostics show the
share of the last such answer (`local_invalid_share`). A recording whose whole
history does not arrive within 30 seconds is read by its last two days
only. Nothing is read while no period entity is enabled, the import is
off and no other part of the integration needs the recordings, except once
after every start to find the recordings of the plant.

A recording that answered before and then no longer answers (404, failing
reads, answers without a valid value), with no other connection answering
it since, keeps its entities and what it recorded. A period it recorded
completely keeps its value; a period it no longer covers (one still
running, a day not finished) has no value from the recordings, and the
counters stand in where there are any, otherwise the value is unknown. A
sum such as the electricity (compressor plus heater) or the environmental
energy then has no value from the recordings either: never the sum of the
parts that still answer. Its days also leave out the days of such a part
that are not finished. Once the recording answers again, its values come
back.

## Period entities

For each recording there are five entities, for example *Total – Heat
produced yesterday (system recording)*. The electricity of a mode is the
sum of its compressor and heater recordings. Enabled by default are
**total heat produced** and **total electricity** for all five periods
(yesterday, current and previous month, current and previous year); all
others are created disabled. An installation that already has these
entities keeps their state; the defaults apply to new entities only.

The solar yield also has *today*, for example *Solar yield today (system
recording)*: the day still running as the plant recorded it so far, in the
plant's days like the other periods. It is disabled by default and never
final: it grows during the day and, after midnight, shows no value until
the plant has recorded the new day. While it is enabled, the day of the
solar yield is read every hour.

While the heat pump defrosts, it takes heat back, mostly from the hot
water: the hot water's heat counter falls in that hour. The plant leaves an
hour with negative energy out of its hourly recording (no value for that
hour), and so out of the days it sums from the hours, but its month values
net it. A day's recorded hot water is therefore too high on a day with
defrosts, and heating plus hot water is more than the total (on a real
installation 0.1 to 1 kWh a day, 4.35 kWh over ten days with 35 defrosts;
hot water over these days 11 % above the counters). The plant does not
count an hour in which it switches between heating and hot water twice: on
that installation, heating plus hot water was the total in every hour with
all three values. The
heat per mode is therefore taken from the counters first; those entities
are named *(calculated)*. The manufacturer's app shows the recorded heat
per mode, so its values for heating and hot water can be higher than these
entities; the total is the same. Each energy entity has a disabled
companion with the other method (*(calculated)* from the counters, or
*(system recording)* from the plant) for comparison. A finished month uses
the plant's own month value, where heating plus hot water is the total (see
below).

Attributes:

| Attribute | Meaning |
|---|---|
| `period_start`, `period_end` | First and last day of the period shown, in the plant's days |
| `source` | `local_recording`, `cloud_recording`, `local_and_cloud_recording` or `counters` |
| `resolution` | `daily` or `monthly` (from which values the period was summed), `hourly` for counters |
| `derived_from` | The recordings, or the counter entity, the value comes from |
| `method` | `recording` or `calculated`, as in the name |
| `counter_history_start` | Only on a *(calculated)* value of a month or year that starts before the counter's statistics in Home Assistant: the first day of those statistics |
| `heat_generator` | `boiler` on the burner, on the boiler's own electricity and, on a hybrid system, on the gateway's heat (see [the heat pump of a hybrid system](#the-heat-pump-of-a-hybrid-system)) |
| `calculated_electric_heater_share_percent` | Only on an electricity from the recordings that is the sum of compressor and electric heater, when both have data in the period and their sum is above 0: the heater's share, heater / (compressor + heater) × 100, one decimal. Not for a value from the counters, the *(calculated)* companion, a heater counted as 0 for want of data (`parts_missing`) or the boiler's own electricity. Not kept in the recorder |
| `hours_recorded`, `hours_in_day` | Only on *yesterday* from the recordings: the hours of the day the plant recorded at all (the most hours any energy recording has a value for) and the hours the day has (24, or 23 and 25 on a change of summer time). Fewer hours recorded than the day has: the plant was off or not reachable for a while, the value lacks those hours. Not kept in the recorder |
| `hours_with_value` | Only on *yesterday* of an energy recording (not a sum of parts): the hours of this recording with a value. Fewer than `hours_recorded`: hours with negative energy (a defrost) the plant left out, see above. Not kept in the recorder |
| `incomplete_days` | Only on a month or year summed from the recordings' days: how many of its days before today the plant recorded only partly (fewer hours than the day has). Not kept in the recorder |

The plant's own electricity recording (`emon/<mode>/electricity`, a heat
pump answers 404 there) is the boiler's auxiliary electricity: its period
entities are named for example *Total – Boiler auxiliary electricity
yesterday (system recording)* (in German *Kessel-Hilfsstrom*). The burner's
entities keep the name *Burner energy*.

A *(calculated)* energy of a month or year sums what the counter entity's
statistics in Home Assistant hold, so it covers the period only from
`counter_history_start` on. The *(system recording)* entity reads the plant's
own history, which can begin earlier, so the two can differ by the energy
before that day (on a real installation 91 kWh of 1,960 kWh this year, with
the counters' history beginning in July). Home Assistant does not mix the
two sources silently: the attribute names the start, and the recording entity
is the one that covers the whole period. The performance factors take such
periods from the recordings where the plant offers them.

A past period (yesterday, previous month, previous year) changes only once
the new period is confirmed by a read after its end. Just after midnight or
the first of a month the entity still shows the period before, with its
dates in the attributes. The values have no state class: they are not
counters. A finished month of energy (and so the months of a year) shows
the plant's own month value once a read after the end of the month has
confirmed it: unlike the days, it nets the defrost hours, so heating plus
hot water is the total (on a real installation November: heating 1786 + hot
water 119 = total 1905 kWh, while the days add up to 128.72 kWh of hot
water). Some plants round older monthly values to whole kWh. Where the
month value holds a value discarded as implausible (it exceeds the month's
days by at least half that value), the month is summed from its days
instead. The hourly
reads bring no month value, so in the first three days of a month an
energy recording whose last month is not confirmed yet (or not reported
yet, while the month before has a confirmed value) is read with its
whole history again every hour until it is (usually twice); until then the
previous month keeps showing the month before. Without a confirmed month
value after these three days, and for every other recording (starts,
working time, temperatures), a month is summed from its days wherever they
are complete. The current month shows the sum of its days (a day with
defrosts counted as the plant recorded it); with a day missing, the sum of
the known days, or the plant's month value read at the start where that is
larger.

A day the plant recorded only partly (off or not reachable for some hours:
every recording lacks those hours) is still shown as *yesterday*, with
`hours_recorded` below `hours_in_day`, and counts in its month as it is
(`incomplete_days`). The performance factors do not use such a day from
the recordings.

A day or month without data (the plant or the gateway was off, `c = 0`) is
a gap, never a zero: yesterday then shows no value (or the counters' value
where the entity uses them), a month with such a day uses the plant's month
value, and a month without data adds nothing to its year. The plant's
placeholder values for such slots are dropped.

A period entity without a value (a previous year the plant has no data for yet,
cooling without cooling operation, a day not confirmed by a second read) shows
the state `unknown`. It shows `unavailable` only when it has no value and no
source of the recordings is attached (for example while the integration unloads). A
source that is attached but does not answer, such as during a cloud outage, leaves
the state `unknown`; a value already read stays available.

## Series without a local path: water softener and boilers

A few recordings exist only in the cloud, under paths a heat pump does not
have. They are read from the cloud only (never through the local data port,
which has no such path) and only for a plant that shows what they belong to.
Each becomes the same five period entities as any other recording, created
disabled; a path that does not answer (404, 403) or answers in a unit other
than the ones below gives no entity at all. Nothing is asked on any other
plant: a heat pump with energy monitoring (`/heatSources/emon`), a room
controller and every plant without the matching readings are not asked for
these paths. A heat pump of an older firmware without `/heatSources/emon` that
shows a heat pump reading counts as a boiler here: its three boiler paths are
asked (a 404 is remembered, at most one read per path and day), and an entity
exists only for a path that answers. A heat pump behind an iCom gateway is
the exception (see [the next section](#the-heat-pump-behind-an-icom-gateway)).

| Recording | Asked on a plant with | Unit accepted | Name |
|---|---|---|---|
| `/recordings/swCircuits/sw1/sensor/water` | a softener circuit (`/swCircuits/sw1/...`) | L, m³ (shown in L) | *Water consumption* |
| `/recordings/heatSources/actualCHPower` | a heat source with a reading a recording belongs to, without the energy monitoring (`/heatSources/emon`) a heat pump has | kWh (in any case), Wh, MWh, kBtu; kW behind an iCom gateway only | *Heating – Boiler energy* |
| `/recordings/heatSources/actualDHWPower` | as above | as above | *Hot water – Boiler energy* |
| `/recordings/heatSources/total/energyMonitoring/consumedEnergy` | as above, and a heat pump behind an iCom gateway | as above; kW behind an iCom gateway only | *Total – Energy consumed* |
| `/recordings/heatSources/actualPower` | as the boiler's heating energy | as above | *Total – Boiler energy* (heating and hot water together: do not add it to the two in the energy dashboard) |
| `/recordings/system/sensors/outdoorTemperatures/t1` | an iCom gateway that shows the outdoor temperature of a CAN system (`/system/sensors/outdoorTemperatures/t1`) | °C, °F (a mean, like the other outdoor temperature) | *Outdoor temperature*, on the device of that reading |
| `/recordings/solarCircuits/sc1/solarYield` | every iCom gateway | kWh, Wh, MWh, kBtu, kW and W (a thousandth of kW); an answer without a unit as W | *Solar yield*, on the solar circuit's device |
| `/recordings/heatSources/hs1/sensor/electricity` | a WDDW2 water heater (it shows `/heatSources/hs1/sensor/electricity` or `/heatSources/hs1/sensor/gas`) | kWh, Wh, MWh, kBtu | *Electricity consumption* |
| `/recordings/heatSources/hs1/sensor/gas` | as above | as energy kWh, Wh, MWh, kBtu (shown in kWh), or by volume m³, ft³ (shown in m³); no answer without a unit | *Gas consumption* |
| `/recordings/dhwCircuits/dhw1/sensor/water` | as above | L, m³, US gallons (shown in L) | *Water consumption* |

The gas of a WDDW2 is kept as energy or by volume, as its answers name it.
When it changes between the two, its series is built anew under a key of its
own (separate entities and statistics, nothing mixed), and the diagnostics
show `unit_changed` for it. Another unit of the same kind (for example after
the device's units were switched) is converted as usual.

A plant with a softener circuit and no heat source reads only the water
recording. On a plant with local access the water or boiler paths are asked
in a short cloud run after the local run; they cost at most one read per
path and day while they do not answer. The recordings take part in the
import into the statistics like the others (water in litres, energy in kWh,
gas by volume in m³);
no counter is calculated for them, so there is no *(calculated)* companion.

The energy monitoring (*Total – Energy consumed*) answers samples of the mean
power; see [samples of the mean power](#samples-of-the-mean-power).

Expected, untested on a real installation: no answer of a softener or a boiler
has been seen yet. The water and the boiler's heat for heating and hot water
are sums per hour, day and month, as for the heat pump; the consumed energy,
and behind an iCom gateway every one of them, is read as samples of the mean
power (see [samples of the mean power](#samples-of-the-mean-power)). If a plant answers
in another unit, the series is discarded (`unit` in the diagnostics), and a
slot of a sum whose count does not fit is not taken (`answer_count_form`),
rather than shown wrongly. Please report such a case on GitHub with the
diagnostics.

## The heat pump behind an iCom gateway

A heat pump behind an iCom gateway records its energy under the energy
monitoring instead of the paths of a K30 or K40 heat pump:

| Recording | Name |
|---|---|
| `/recordings/heatSources/total/energyMonitoring/outputProduced` | *Total – Heat produced* |
| `/recordings/heatSources/total/energyMonitoring/compressor` | *Total – Compressor electricity* |
| `/recordings/heatSources/total/energyMonitoring/eheater` | *Total – Electric heater electricity* |
| `/recordings/heatSources/total/energyMonitoring/consumedEnergy` | *Total – Energy consumed* |
| heat minus compressor and heater (calculated) | *Total – Environmental energy* |

They are read from the cloud for an iCom gateway whose plant kind is
`heat_pump` (the heat source type `hs1/type` reports a heat pump, see
[system components](system-components.md)); of the three boiler paths only
the consumed energy is then asked. They are read as well for
an iCom hybrid system whose heat pump is reported (a heat pump type at one
heat source and a boiler type at another): the plant kind stays `hybrid`,
and its boiler series are read as on any boiler. A hybrid system known only
from the names of its resources reads no heat pump series. Expected,
untested on a real installation. An iCom boiler, an iCom gateway whose plant kind is not known yet
and every other gateway read exactly as before. Each recording that answers
becomes the five period entities, and the electricity (compressor plus
heater) a measure of its own; enabled by default are the heat produced and
the electricity, as on a K40. There is no counter of the integration for
them, so there is no *(calculated)* companion. A path that answers 404 is
asked again once a day; one in a unit other than kWh (in any case, for
example `KWh`), Wh, MWh, kBtu or kW gives no entity. The diagnostics
show the unit each of the four answered in, whether it was taken or not.
All four are read as samples of the mean power (see
[the next section](#samples-of-the-mean-power)).

When the electric heater recording has no data at all in a period (every
slot without a count) while the compressor has, the electricity of that
period counts the heater as 0, and its period entity has the attribute
`parts_missing: [eheater]`. A period without compressor data stays without
a value. This applies to this electricity only: the electricity of a K30 or
K40 falls back on the counters instead.

The consumed energy is the electricity of the heat pump as the gateway counts
it. It is a measure of its own with its five period entities, disabled by
default, and it is never added to the electricity (compressor plus heater):
whether it holds the heater as well is not known yet, so the two are kept
apart and nothing is counted twice. Use either *Total – Electricity* or
*Total – Energy consumed* in the energy dashboard, not both.

Every iCom gateway (heat pump or boiler) is asked for the solar yield of the
first solar circuit (`/recordings/solarCircuits/sc1/solarYield`), read as
samples of the mean power like the energy monitoring; W is taken there as
well. Where it answers it becomes the five period entities *Solar yield* on
the solar circuit's device (disabled) and a statistic; a 404 is asked again
once a day. A solar yield an earlier version read for the diagnostics only is
read again. Values above the plausibility bound are discarded, which also
catches W and kW mixed up. Expected, untested on a real installation.

The compressor and the electric heater have period entities of their own,
*Total – Compressor electricity* and *Total – Electric heater electricity*,
enabled by default. The environmental energy follows from these recordings
as well: *Total – Environmental energy yesterday
(calculated)* and the other four periods, the heat produced minus the
electricity (compressor plus heater, a heater without any data in the period
counted as 0 as in the electricity, with `parts_missing`). It has no value
when the difference is negative or when the heat or the compressor has no
data in the period, and it is enabled by default. An existing installation
gets these entities enabled once with the update, unless you disabled them
yourself.

Confirmed on a real iCom heat pump (Compress 6000 AWM, #467):
the heat produced and the electricity of yesterday, this month and this year
matched the values of the manufacturer's app to its rounding
(for example 40.17 kWh against 40.2 kWh heat yesterday, 15.07 kWh against
15.1 kWh electricity yesterday). The consumed energy has answered on a real
iCom heat pump, in a unit earlier versions did not take; the diagnostics show
that unit, also when it is taken. The environmental energy is calculated from
the confirmed recordings and was not compared with the app.

## Samples of the mean power

The energy monitoring (`/recordings/heatSources/total/energyMonitoring/...`)
of an iCom gateway, and the consumed energy of a boiler behind a K30 or K40
gateway as well, answers each slot as the
sum `y` of `c` samples of the mean power, for example about 60 per hour and
about 1,440 per day: a day of 420 from 1,439 samples is 7 kWh. The energy of
a slot is the mean `y / c` times the hours of the slot, whatever the sample
rate: one hour for an hour, the hours of the day for a day (23 or 25 on a
change of summer time) and the hours of the month for a month of the year
interval. A slot still running counts the hours elapsed so far. A slot with
`c` 0 stays a gap. Because the mean is a power, a unit of power (kW) is taken
for these recordings behind an iCom gateway. kW is never taken from a K30, K40
or other gateway (also not for the consumed energy of a boiler there).

Behind an iCom gateway every energy recording is read this way, the boiler's
heat for heating and hot water (`actualCHPower`, `actualDHWPower`) as well,
and kW is taken for each of them there. A stored month of such a recording
whose count is above its hours is corrected in the first run that knows the
iCom gateway (`months_corrected`). A K30, K40 or other gateway reads its
energy sums exactly as before.

Before 0.9.3 the months of such a recording (the consumed energy)
were taken with the sum as it was, up to about 60 times too high, and the hours
and days only for a count of up to 60 per hour. When the recordings are loaded,
a stored month of such a recording whose count is above its hours (only such
a month was kept too high) is corrected to the mean times its hours when it
ended, and read again when it is still running; the diagnostics count
this as `months_corrected`. Days and hours stored before stay as they were
(they differ only where samples were missing). With the import on, a row of
the statistics that was made from such a month is imported again when it is
still among the rows kept for comparison (the last eight days); an older one
stays in the statistics. To replace it, use **Delete the imported statistics**
in the options and switch the import on again.

## The heat pump of a hybrid system

On a hybrid system (a heat pump together with a boiler) the gateway's energy
recordings (`/recordings/heatSources/emon/...`) count the boiler's heat. The
gateway keeps recordings of the heat pump under its heat source:

| Recording | Content |
|---|---|
| `/recordings/heatSources/hs2/emon/total/outputProduced` (also `ch`, `dhw`) | Heat produced by the heat pump |
| `/recordings/heatSources/hs2/emon/total/compressor` (also `ch`, `dhw`) | Electricity of its compressor (the heat pump of a hybrid system has no electric heater) |

They are asked for a plant with a burner share (burner energy in the
gateway's counters, or a hybrid manager) whose heat pump reports counters of
its own under that heat source (for example
`/heatSources/hs2/emon/totalConsumption`, see
[calculated values](calculated-values.md)), and only for that heat source
(`hs2` to `hs6`). A hybrid system without such counters (plant kind
`hybrid`, see [system components](system-components.md)) is asked for those
of `hs2`, the heat source of a hybrid system's heat pump; only the recordings
that answer are kept. A plant with a heat pump only and an iCom gateway are
never asked. With a local
access they are read through the local data port like the other recordings;
the cloud is asked only for those the local access does not answer. Without
a local access the cloud reads them like the nine energy recordings, with
the same limits, and before them, so that their history (back-fill) comes
first. A path that answers 404 is remembered and asked again once a day.

Their period entities exist for the current month, the previous month and
the current year, for total, heating and hot water: the heat pump's heat
(*Heat pump – Total – Heat produced this month (system recording)*), its
compressor's electricity and its environmental energy (*Heat pump – Total –
Environmental energy this month (calculated)*: heat minus electricity,
unknown when negative or when either has no data in the period). The total
heat and electricity are enabled by default, the rest disabled. They use the
days read anyway (no reads of today for them). An entity appears only for a
recording that has answered (the environmental energy only with the heat and
the compressor of its mode); a plant with a heat pump only never gets them.
The import into the statistics takes the recordings like the others (named
for example *Heat pump – Total – Heat produced (system recording)*).

The performance factors and the environmental energy of the heat pump use
them for yesterday, the months and the years. A hybrid system whose heat
pump reports no counters of its own gets its factors of yesterday, the months
and the years from these recordings alone, once the heat and the compressor
of the mode have answered (`basis: heat_pump_recordings`, see
[calculated values](calculated-values.md)). On such a plant the period entities of the
gateway's heat (total, heating, hot water) carry the attribute
`heat_generator: boiler` when the heat pump reports counters of its own or
at least one recording under its heat source has answered. A hybrid system
without such counters whose `hs2` recordings have not answered (for
example all with 404) gets no such attribute.

The period entities of the gateway's heat (total, heating, hot water, also
the *(calculated)* ones) and their statistics are named after the boiler on
every detected hybrid system (a hybrid manager or hybrid system is detected, or the plant kind is `hybrid`), for example
*Boiler – Total – Heat produced yesterday (system recording)* (in German
*Kessel – Gesamt – Erzeugte Wärme gestern (Anlagenaufzeichnung)*), as the live
entities are. Unique IDs stay; the entity IDs follow the names, on an existing
installation once with the update (see
[Entity IDs follow the names](entities.md#entity-ids-follow-the-names)).

Expected, untested on a real installation: the paths follow the local data
port's list of recordings for the heat sources hs2 to hs6; an answer of a
real hybrid system has not been seen yet, with or without the heat pump's
own counters (not yet confirmed on a real hybrid system without them, #138).
Please report on GitHub with the diagnostics whether `hs2_total_heat` and
`hs2_total_compressor` show `ok` there.

## Import into the statistics

**Settings → Devices & services → Bosch/Buderus Home Comfort → Configure →
Plant recordings.** When switched on, every completed hour becomes a row of
an external statistic of the integration (`bosch_buderus_heating:rec_…`, one
per recording and gateway): energy, starts and working time as running sums,
temperatures as hourly means. On the first import the history is filled:
hourly where the plant still has hours, before that one row per day at
midnight, and before the first recorded day one row per month for the rest
of the month.

- Use **either** these statistics **or** the counter entities in the energy
  dashboard, not both: both count the same energy.
- **No fixed price for these statistics.** Home Assistant offers a fixed price
  (or a price entity) in the **Energy** dashboard only for counters that are
  entities. An imported external statistic has no such choice, so no cost can
  be assigned to it there. If you want costs, use the counter entities of the
  integration in the dashboard instead of the statistics (not both, see
  above).
- An hour is imported once it ended at least 15 minutes ago and two reads
  gave the same value; the hour still running is never imported. Every run
  reads the last 48 hours again; a changed hour is imported again from
  there on, so the sums stay consistent. Before Home Assistant 2026.11 the
  recorder cannot clear a range of rows: the rows are written over, and an
  hour that is now a gap gets a row without energy.
- A write that fails is tried again in the next run; nothing counts as
  imported before it was handed to the recorder. A failing recording does
  not stop the others or the entities' values.
- Hours without data (`c = 0`, for example while the plant was off) stay
  gaps, never zeros. Nothing is interpolated. This includes the hours the
  plant leaves out for their negative energy (a defrost, see
  [period entities](#period-entities)): the imported hours of hot water (and
  heating plus hot water against the total) are higher than the counters by
  that energy, as in the plant's days.
- **Month correction.** Every finished month of energy in the statistics
  ends up with the value the recording entity shows for that month
  (*previous month*, see [period entities](#period-entities)); a year is the
  sum of its months, so it is the entity's year as well. Once that value is
  final (the plant's month value confirmed by two equal reads after the
  month), the difference between it and the rows imported for the month is
  written as **one row in the last hour of the month** (with that hour's own
  energy where it has some). Hot water then has, for example, 119 kWh in
  November instead of 128.72, and heating plus hot water is the total for
  the month. A negative correction shows as a negative hour on the last
  evening of the month. Rows already imported are never changed for it.
  Details:
  - Every difference of half a hundredth (0.005 kWh, the resolution of the
    plant's values) or more is corrected, whatever its size or sign
    (`import_month_fix_not_needed` below that).
  - The last hour of the month (and what follows) waits for the month value,
    at most 3 days after the month. With the local access it is usually
    confirmed within about two hours; read from the cloud it can take a day
    or two, and the new month's rows come only then. It also waits when the
    plant has not reported the month yet but has a confirmed value for the
    month before. Without a confirmed value the entities count the month's
    days, and so does the import (`import_month_fix_unconfirmed` while the
    value is not final); should the plant's value be confirmed later while
    the month's last row is still kept (8 days), the month is imported again
    with it.
  - Where the plant's month value holds a value discarded as implausible
    (see [plausibility bound](#plausibility-bound)), that is, it exceeds the
    sum of the month's days by at least half that value, the month is
    counted from its days, in the entities as in the statistics; with a day
    missing the plant's month value stays for both. Where the plant's own
    day value holds a discarded hour as well (the day stays within its
    bound), the month does not exceed its days, so the plant's month value
    stays: the hour remains a gap in the statistics, and the month's
    correction brings its energy back in the month's last hour, once, so
    the month still equals the entity. The diagnostics count such months
    (`import_month_doubtful`).
  - Every energy recording, for every heat source including the heat pump
    of a hybrid system and an iCom gateway, local and cloud alike; not
    starts, working time or temperatures.
  - **Days:** as a rule a day of the statistics is the entity's day
    (*yesterday*). Exceptions: the last day of a corrected month also holds
    the month's correction (the plant nets the defrost hours only in its
    months, not in its hours and days), days the import fills from a
    month's rest (days without data of their own) have no day of their
    own, and a day with a discarded hour that the plant's own day value
    holds lacks that hour (the entity shows the plant's day).
  - Only a month the import has from its first day on. An import begins at
    the plant's first recorded month and fills that month up to its month
    value anyway (see above); `import_month_fix_partial` only guards an
    import that began within a month.
  - The correction is written once: after a restart, a lost save or a new
    import it is written again in the same hour, replacing the earlier row,
    never on top of it. Should an hour of the month or the month's value
    change later (within the 8 days of rows the import keeps), the month is
    imported again from there with a new correction, also when the month
    needed none before and its last hour has no row.
  - The diagnostics count the corrections written per recording
    (`import_month_corrections`, again after such a change), without
    values.
  A running import does not correct months that ended before the update to
  this version; a new import (a new entry, or the import switched on for
  the first time or after deleting the statistics) corrects every month of
  the history. So the months, and the years made of them, match the
  entities for every month corrected this way; a month value that changes
  more than 8 days after its month is not followed.
- Values with a start more than an hour ahead, before the first recorded
  day, below zero or above the plausibility bound (90 kWh per hour for a
  heat pump, 500 for a boiler, days and months scaled, see
  [plausibility bound](#plausibility-bound)) are discarded and counted in
  the diagnostics. The bound only catches obvious garbage. A discarded
  hour counts as a gap: it gets no row, the other hours of its day are
  imported, and a day summed from its hours is summed up without it. A
  month of energy still ends at the value of its entity: where the plant's
  own day and month values hold the discarded hour, the month's correction
  brings its energy back in the month's last hour (see above).
- A day whose hours cannot be placed on a change of summer time is imported
  as one day.
- Switching the import off keeps what was imported; switching it on again
  goes on from the last imported hour.
- A reload of the entry (a changed option, for example) goes on from the
  last imported hour as well: the integration saves its record of the
  recordings when the entry unloads. Should that record be older than the
  imported rows (Home Assistant ended without saving, after a power cut for
  example), the rows after its last imported hour are written again
  (counted as `import_rows_unknown`); writing them again never lowers the
  sum.
- The statistic IDs are derived from the gateway with a key of this Home
  Assistant: a new entry for the same gateway continues the same statistics
  and writes the available history again on top of the sum before it; the
  earlier rows from there on are replaced (a day the plant now only has as
  a day leaves no hourly rows behind).
- **Delete the imported statistics** (with a confirmation) removes the
  imported statistics of the entry and switches the import off. Removing the
  entry keeps the imported statistics, as Home Assistant does for every
  statistic; the integration's own record of the recordings is removed.
  Right after the removal, a repair under **Settings → System → Repairs**
  offers to delete them (until the next restart of Home Assistant). Later,
  set up the gateway again and delete them in the options; a new entry for
  the same gateway uses the same statistics.
- Values the plant no longer has (after a reset or a new controller) stay
  imported; a confirmed hour or day that a later answer reports without
  data keeps its value (counted as `gap_after_value`).
- In a time zone off the full hour (for example India, Nepal, Iran,
  Newfoundland, central Australia) nothing is imported: the recorder takes
  rows on full UTC hours only. The diagnostics show
  `time_zone_on_the_hour: false`; the period entities work as usual.

## Counts that do not fit

Energy, starts and working time are sums with one value per hour (except the
[samples of the mean power](#samples-of-the-mean-power)): the count
`c` is 1 for an hour and, for a day, the number of hours with a value, at most
the hours of the day (24, or 23 and 25 on a change of summer time). A gateway that answers minute values instead
(`c` 60 per hour, `y` the sum of the minutes) would show about 60 times too
much, so a slot whose count does not fit is not taken. Nothing is
interpolated; the slot stays a gap, and the diagnostics count it as
`answer_count_form` under the events of the recording. Temperatures are means and
volumes are not judged. A day with a count below the hours of the day (the plant
was off for some hours) is taken as it is; only a count above the hours of
the day is discarded. Please report a plant that shows
`answer_count_form` on GitHub with its diagnostics.

A slot without a count (`c = 0`) that still names a value (for example
`y = 5`) stays a gap as well. It is counted in the diagnostics as
`answer_gap_with_value` (one event per answer read, so the number grows with
every read of the same answer); the usual placeholders (`y` 0 or 1), a
negative `y` and slots still to come are not counted.

On a K30 or K40 gateway such a slot is a value, as the apps read it: a
slot without a count whose sum is above 1 counts as one value per hour of
the slot (an hour, the hours of the day, the hours of a month), for the
energy, the starts and the working times, in the cloud and locally. A
temperature, a series of mean power samples, the placeholders 0 and 1 and
slots still to come keep their gap. Such a slot is still counted as
`answer_gap_with_value`. Every other gateway keeps the gap.

A local recording is read slot by slot, like a cloud recording: a slot that
is no pair of numbers or has a negative count is left out
(`answer_invalid_value`), and a group whose end lies before its start is left
out (`answer_reversed_group`); the other slots and groups are kept. An
answer without a single valid slot is a failed read (state `invalid`, see
above); one in which more than half of the slots are not valid is taken and
logged once per start (`local_invalid_share`, see above). A
recording type other than `actual` does not drop the recording, and a group
of another sample rate is left out as `answer_unknown_rate`.

## Plausibility bound

An energy value above the bound per hour (a day 25 times, a month 745 times
the bound) is discarded as `implausible`; a discarded hour is a gap among the
hours, while a finished month of the statistics still ends at the value of
its entity (see [Import into the statistics](#import-into-the-statistics)). The
bound is 90 kWh per hour for the recordings of a heat pump. A recording that
counts a boiler has 500 kWh per hour: the boiler recordings
(`actualCHPower`, `actualDHWPower`, the consumed energy), a burner part and,
on a boiler or a hybrid system (plant kind), every energy recording of the
gateway itself. The bound is never below 1.5 times the nominal output the
component table knows for the plant's heat generators. The diagnostics show
the plant-wide bound as `plausibility_limit_kwh_per_hour`, and a different
bound of a recording under that recording.

## Diagnostics

The section `recordings` of each gateway shows, without values, dates or
identifiers: whether the import is on, the state per recording (`ok`,
`missing`, `forbidden`, `unit`, `failed`, locally also `invalid`) for local and cloud, how many hours, days
and months are known, how many hours the import is behind, discarded values
with their reason, local and cloud differences, days whose hours could not
be placed, the last runs (reason, source, number of reads, and for an
import that failed the number of recordings) and whether the
plant's UTC offset differs from the time zone of Home Assistant, and the
plausibility bound per hour. Also: `time_zone_on_the_hour` (`false`: the
import waits), `local_paths_read_by_days_only` (recordings whose whole
history did not arrive in time) and `cloud_paths_left_out` (cloud
recordings left out for a while after a failed read), and on a hybrid system
`heat_pump_source` (the heat source whose own recordings are read, for
example `hs2`, with its recordings listed as `hs2_total_heat`,
`hs2_total_compressor` and so on, and `heat_pump_source_basis`: `counters`
for a heat pump with counters of its own, `plant_kind` for a hybrid system
without them), on an iCom heat pump `icom_heat_pump: true`
with its recordings `monitoring_total_heat`, `monitoring_total_compressor`,
`monitoring_total_eheater` and `sc1_solar_yield`, and per recording the
`unit` it answered in when that unit was not taken (for the solar yield
and the four recordings of the energy monitoring also when it was taken),
as written and cut to 16 characters, left out when it holds a character that
cannot be printed (the unit only, never a value);
a recording left out for its unit is asked again as soon as a version takes
that unit, and once when an earlier version kept no unit for it;
`unit_assumed: kWh` for an energy recording whose last answer named no unit
(with the event `answer_unit_assumed_kwh`), `unit_changed` for the gas of a
WDDW2 whose kind of unit changed, `local_invalid_share` (above 0.5) while the
last local answer taken held more than half invalid slots, and the event
`answer_gap_with_value` (see
[counts that do not fit](#counts-that-do-not-fit)), and the events of the
month correction (`import_month_corrections`, `import_month_fix_…` and
`import_month_doubtful`, see
[import](#import-into-the-statistics));
a run reports
`cloud_paths_left_out`, `cloud_backfill_left` and
`import_rows_not_on_the_hour` where they apply.

## Limits

- Values are read only while Home Assistant runs; missing hours are filled
  from the days after a longer stop (the plant keeps hours for about ten
  days).
- The days of the periods follow the plant. When the time zone of Home
  Assistant differs from the plant's, the attributes show the plant's days.
  Which day is current is decided by Home Assistant's clock in Home
  Assistant's time zone, not by the gateway's clock: Home Assistant keeps its
  statistics in one time zone, and a gateway clock that runs wrong would
  otherwise move values into the statistics of another day. If Home Assistant
  uses another time zone than the plant, or the gateway's clock runs wrong,
  hours around midnight can land on the day before or after; the disabled
  sensor **Gateway clock deviation (calculated)** shows how far the gateway's
  clock is off.
- Tested with constructed answers; not yet confirmed on a real iCom boiler
  or a plant above 60 kW: the samples of the mean of every energy recording
  behind an iCom gateway, the heater counted as 0 and the boiler's bound.
- A plant with more than one heat source records per heat source in paths
  the integration does not read yet. The same holds for a plant with more
  than one softener circuit: only `sw1` is read.
