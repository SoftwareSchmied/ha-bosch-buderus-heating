# Local access for iCom gateways

iCom gateways (KM200, KM100, KM50, IP inside, MB LAN 2 and MB LANi, the
IVT/Bosch IP module) can be read from your home network as well as through
the cloud. The local access reads over the gateway's own encrypted web
interface on port 80 and supplies readings like any other local access; it
does not replace the cloud. Changes take the same way as the readings, and the
other way takes over when the first cannot take them (see
[Writing](#writing)). Without a cloud account, an iCom gateway can also be
set up on its own; the system is then read in full from the gateway and
controlled through it. German version: [icom-local-access.de.md](icom-local-access.de.md).

## What it needs

- Either the gateway is set up in this integration through the cloud
  connection (the local access then belongs to that system), or it is set up
  without a cloud account (see [Without a cloud account](#without-a-cloud-account)).
- The **gateway password** from the sticker on the device (dashes and spaces
  are ignored) and the **private password** (the personal password of the
  gateway, 4 to 16 characters, upper and lower case count): the one you set for
  it in the app when pairing the gateway, or in the old device app of the
  gateway (for example MyDevice). It is not the password of your app account
  (SingleKey ID or MyBuderus account). If you never set one, or it was reset, the
  local access cannot be set up; the dialog then says that the gateway has no
  private password stored. There are two ways to set it:
  1. Preferably in the old device app that connects only locally (for example
     MyDevice, EasyRemote or IVT Anywhere), with the phone in the same Wi-Fi
     as the gateway.
  2. In the current app (HomeCom Easy, MyBuderus): when you pair the gateway
     and it has no private password stored, the app asks for a new one.
     Pairing in the cloud app does not always set the password on the
     gateway, though; if the dialog still says that none is stored, set it in
     the old device app.

  Then enter the same one here. When a gateway is reset after its local
  access was set up, there is a third way (see
  [After a reset of the gateway](#after-a-reset-of-the-gateway)); apart from
  that the integration never sets this password, and it never changes one
  that is set. The most common cause of "could not be decrypted" is a private
  password that differs from the one the gateway has: if you are not sure
  which one that is, set it again one of these ways. A password entered on the
  display of the heating appliance proves nothing about it.
- The private password is used exactly as typed. If the gateway's answer cannot
  be decrypted with it, the setup also tries the same answer without spaces at
  the start and end of the password (no further request); if that fits, that
  form is saved. The same holds when the address is left empty and the
  gateway is searched. The diagnostics show which form fitted
  (`private_password.variant`: `exact` or `trimmed`).
- The address of the gateway in your home network (an IP address or host
  name), or none: then the gateway is searched (see
  [Finding the gateway](#finding-the-gateway)). A fixed address (a reservation
  in the router) saves you from setting it up again.

## Set up

1. Open the integration, **Configure**, then **Connections**. After adding
   the integration with **Cloud and local access** and an iCom gateway, the
   dialog continues here by itself.
2. Choose **Set up local access (iCom gateway)**. It is offered while a system
   fits: a system of the cloud whose gateway is not known as another kind.
3. Choose the system, unless only one fits.
4. Enter the address, the gateway password and the private password.

The setup reads the gateway's own ID once. If it is the gateway ID the cloud
knows for that system, the gateway is recognised by it. Spaces, separators,
line breaks and letter case in the ID do not count, and it is kept without
spaces. A wrong password is named separately.

How a gateway's own ID relates to the cloud's is not known for every gateway.
So if the gateway reports no usable ID (none at all, empty or a placeholder such
as -1) or one that differs from the cloud's, the setup compares what the gateway
answers with what the cloud has just read for the same paths: firmware and
hardware version, type, brand, outdoor temperature (within 2 K, cloud reading at
most 15 minutes old), system pressure and the number of starts. If at least two
readings agree, at least one of them a live value (temperature, pressure or
starts), the gateway is recognised by its values; later checks then read one
stored version value instead of the ID. If that value changes later (for
example after a firmware update), the values decide again as at setup; when they
confirm the gateway, the stored value is renewed (the access starts once more
with it). Only a clear contradiction (another version, type or brand, or a live
value far off) stops the setup as another gateway. The cloud reads the
versions, type and brand only when it looks for the devices (at the start, a
reload or a rescan): a different one counts as a contradiction only when the
cloud read it after the gateway was last recognised locally (at setup: within
the last 15 minutes); an older reading is left out. If too little agrees (for
example because the cloud has no current values yet), the access is set up
**unverified**: it reads the gateway without an identity check, so a missing or
odd ID never stops it. Even then, at least one answer of the check must decrypt
with both passwords: if no answer did yet (no ID path, no value compared), the
setup reads one path every iCom gateway answers (the firmware version, else the
system or the heating circuit directory); an answer that decrypts to readable
text that is no JSON object counts as well. A device that refuses every request
(401, 403, 404) is never set up. These paths follow the rule of the ID path
below: if they answer with a server error, a request timeout (HTTP 408), an
overload message or an empty answer instead, the gateway may only be busy:
the setup asks you to try again later, and nothing is saved. Another refusal
(for example HTTP 400 or 410) asks you to check the address; a later path
that decrypts still sets the gateway up, and a busy path outweighs a
refusal. The same holds when the gateway's own ID
path answers with a server error, a request timeout (HTTP 408) or an empty
answer; any other refusal of the ID path asks you to check the address. An ID
path that answers with readable text that is no JSON object counts as a gateway without an ID. The way used is shown in the diagnostics
(`identity_method`: `uuid`, `values` or `unverified`), together with what
the gateway reported as its ID (only its kind, length and whether it holds
digits only, hex digits or other characters, never a character of the ID) and
how many values agreed (`setup_check`). To
change the address or a password later, open the access under **Connections**
and choose **Change iCom access data**.

Local values are **on** after the setup: the existing entities show the
current local value of a reading that both accesses provide, and changes go
through the local access first while it is ready (see [writing](#writing)).
Without a ready local access, the cloud stays first. To keep the cloud values,
switch off **Use local values for existing entities** under the access; a
saved choice stays. An iCom access set up with an earlier version, where no
choice was saved, uses its local values too. Without a usable cloud, local
values are used anyway (see [source selection](source-selection.md)).

## What it reads

Alongside a cloud connection, only the readings of the [pair catalog](observation-pairs.md): the same paths the
cloud offers for outdoor temperature, circuit and hot water status, setpoints,
modulation, flame, pressure, supply and return temperature, energy and operating
counters. The circuits (heating circuits, hot water circuits, heat sources) come
from the directories of the gateway. A path the gateway does not offer is
asked again after a week; one that gave a value before is missing only for
now and is asked again much sooner (see [Gentle access](#gentle-access)). The local access creates no entity of its own, and
it reads no schedules, holiday settings or recordings (apart
from the survey below, which notes only how the gateway answers). It also
reads the gateway's fault list (see [Faults](#faults)).

A value read locally replaces the cloud value only when its type and unit
agree with the cloud's, and only for readings the pair catalog lists.

**Readings the cloud refuses (#157):** some iCom gateways answer readings
locally that the cloud refuses (403) or never reaches, because they lie below a
directory the cloud refuses. For a fixed list of reviewed readings (pump
modulation of a heating circuit, the heat source's supply temperature and
setpoint, the low loss header temperature, circuit status, operating times,
water flow and some disabled technical values, see [entities](entities.md)) the
local access reads them itself, but only while the cloud's last discovery
refused them (403, 404) or never reached them; operating times and the
consumption recording are asked of the cloud first. The value feeds the entity
the cloud's reading would have (same unique ID, name and rules): if the cloud
answers the reading later, it continues that entity and the local access stops
reading it. This is the only case in which an iCom access adds entities. The
reads go in the access's own turns: measured values every two minutes, texts,
operating times, energy values in kWh and settings (such as the nominal
powers) every five minutes, readings disabled by default every 15 minutes.
Once Home Assistant knows the entities of a reading, their use decides: a
reading an enabled entity shows is read at the period of its kind, also one
that is disabled by default and that you enabled; a reading only disabled
entities show is read every 15 minutes. A reading a calculated value uses
(for example a heating circuit's pump modulation for its activity) is read at
the period of its kind, also while its own entity is disabled, and the
calculation takes no answer older than three of those periods. Enabling or
disabling an entity changes this within a minute, without a restart; a reading
no calculated value uses any more then goes back to the pace of its own entity. Every 15 minutes it also reads the gateway's installer access,
installer write access and logging consent (`/gateway/instAccess`,
`/gateway/instWriteAccess`, `/gateway/logging/userAcceptance`; enabled
diagnostic sensors showing on or off, any other value as reported, only shown,
`/gateway` is never written) and the holiday
state each heating and hot water circuit reports
(`…/holidayMode/activated`, the disabled binary sensor *Holiday active
(device report)*). A reading the gateway refuses as well is not asked again until the next
survey of the tree answers it; one it answered before is asked again after 5 and
15 minutes and then hourly (#166). Diagnostics: `local_supplements` (path,
period, state, code, age and `display`: why the entity shows no value, such as
`negative`, `null` or `off_marker`, with `device_code`, the name of the error
entry such as `open`; never a value). Expected, untested with values on a real
installation.

**Named readings (#166):** these readings have names, units and the rules
above (placeholders, plausible range, state list); entities created for them
before without a name keep their unique IDs and entity IDs. Enabled: the
supply temperature setpoint of a heating circuit
(`/heatingCircuits/<hc>/supplyTemperatureSetpoint`), the second hot water
temperature, the current power of the heat source (total, heating, hot
water) and its flue gas temperature. Disabled, with an unclear meaning and
named after the path: the burner power setpoint, the gas air pressure (Pa)
and the energy monitoring settings (tank levels, correction factor, start
time). The setpoint's states `off_heat` and `off_cool` (the circuit is
switched off) show unknown with `reported_state: off`. They belong to the
same list: where the cloud offers them, the cloud's reading is the entity;
where it refuses them, the local access reads them as above. See
[entities](entities.md).

For a system without a cloud account the whole tree is read instead (see
[Without a cloud account](#without-a-cloud-account)).

**Survey of the tree for the diagnostics:** with and without a cloud account,
the local access surveys the gateway's tree about ten minutes after the gateway
was first recognised and then every 24 hours. It reads the directories below
`/heatSources`, `/heatingCircuits`, `/dhwCircuits`, `/solarCircuits`, `/system`,
`/gateway`, `/application`, `/gservice-tariff`, `/devices` and
`/systemStates` (the usual iCom roots; a 404 is an answer too), every path
they name, a few paths that some heat pumps answer
without listing them (such as `/heatSources/sensors/compressorTemp`,
`/heatSources/systemPressure` or, per heating circuit, `pumpModulation`), the
readings the access reads for the cloud (above) and the paths the cloud refused
with 403; of `/recordings` only the names of its first level. A path read before
the directory that names it counts as `listed` too. It notes per path only the
result (`ok`, `http_403`, `http_404` or another code), the type, the unit and
whether it is writable, never a value; of `/heatSources/{hs}/info` and
`/heatSources/delayTimer` also the field names of the entries and how many
entries of each kind there are (`entry_structure`). The survey creates no entity, changes no
value and shows no repair note; it is only shown in the diagnostics of the entry
(`tree_inventory`, see [diagnostics](diagnostics.md#icom-local-access)). It uses
the same client, gap and turns as the other reads and reads only while none of
the access's own reads is due and, without a cloud account, while the system's
view has not read for ten seconds. It reads at most 400 paths and six path
levels deep and ends early at the first failed connection, after three unusable
answers in a row or with any pause of the access (an overload answer pauses the
access as usual); the next survey follows at its next date.

## Gentle access

These gateways are slow, and several reports say they stop answering after days
of frequent requests until their power is interrupted. The local access
therefore:

- sends one request at a time, with a gap of at least one second after each;
  this also holds while the integration reloads and while a dialog checks the
  gateway's address: every request to the same address waits for its turn;
- reads live values every two minutes at the earliest, settings and energy
  values every five, counters and the firmware every 15, descriptive values
  hourly and identifiers daily (the access's **local polling frequency** can only
  make this slower; values below two minutes count as two minutes). It reads
  all the time, so the values are there for automations and the history; the
  MyDevice app reads every 15 seconds, but only while its home page is
  shown;
- stops asking a path that answered 404 or 403 for a week, but only when it
  never gave a value. A path that gave a value since the start (or that the
  survey of the tree answered) and then answers 404 or 403 is missing only for
  now (#166; such gateways can answer 404 for a path they have when
  they are busy or starting): it is asked again after 5 and 15 minutes and
  then hourly until it answers. Its last value stays until it expires (three
  periods), then the entity is unavailable; once the gateway answers again,
  the value is back at once. A circuit directory that listed circuits and
  answers 404 or 403 keeps its circuits the same way. Diagnostics:
  `transient_not_found` per path; an unusable answer of the path ends it,
  a failed request (for example a timeout) keeps it;
- treats a path the gateway answers unusably (a server error, an empty
  answer, a text that is no JSON object such as null, a number, a list or a
  cut-off text, or one nested more than 64 levels deep) as a
  failure of that path only: the other values read on, and the path is asked
  again after a minute. Only six such answers in a row, without any usable one
  between them, pause the access;
- pauses all reading after two failed requests in a row (no answer within
  10 seconds, no connection, an answer that is no encrypted text): first for a
  minute, then two, five, ten, twenty and finally thirty minutes for as long as
  the failures continue. An overload answer (429, 503) pauses for at least its
  Retry-After time. A reading that works again ends the series;
- keeps the values of a confirmed access during the first pause, but withdraws
  them after three missed periods or from the second pause on;
- stops completely, without further requests, when two answers in a row cannot
  be decrypted (wrong or changed password; a single one, also right after a
  restart, is only looked at again after a minute). The access then shows
  "sign-in required" or "not reachable" until you enter the data again; an
  answer that decrypts to readable text is not counted as such, even when it
  is no JSON object;
- judges a gateway set up by its own ID that later reports no ID, an ID that
  says nothing (empty, a placeholder such as -1, or readable text that is no
  JSON object) or another ID, and one
  recognised by a stored version value that later reports none or another one
  (for example after a firmware update), by its values, as at setup: only a
  clear contradiction pauses the access (its values are withdrawn and it
  looks again after the pause); otherwise it reads on, confirmed by the values
  or unverified. A firmware update therefore never stops the access. The
  diagnostics show the last such check (`identity_check`); an unverified
  access checks no ID at all;
- confirms the gateway at each check only with an answer of that check that
  decrypts with both passwords; a gateway that offers no ID path is asked for
  one path every iCom gateway answers. If none decrypts and each of those paths
  refuses the request (401, 403, 404), for example because another device got
  the gateway's address, the values are withdrawn and the access pauses as if
  the gateway did not answer, which also starts the search for it (see [Finding
  the gateway](#finding-the-gateway)). What that device refused does not count
  for the gateway: once the gateway answers at its address again, its paths and
  circuits are read at once, and so are the readings it reads for the cloud (not
  only after the next survey). If a path answers with a server error or an empty
  answer instead, the gateway may only be busy: the access pauses with the
  reason `identity_unavailable`, keeps its values through a first pause and
  looks for no other address. The diagnostics note it
  (`identity_check.answer_decrypted`);
- pauses the same way when the device at the address refuses the check
  otherwise (for example HTTP 400 or 410 on the ID path or, without one, on
  those paths) and tries again after the pause. When three checks in a row end
  like this (about three minutes after the first refusal), a repair note says
  that the iCom gateway does not answer as expected at its address, names the
  address and points to **Change iCom access data**. Any other result of a
  check (the gateway recognised, busy, a missing path) starts the count again.
  The note disappears as soon as the gateway is recognised again, when the
  entry is unloaded or removed, and when the access gets new data; it is not
  kept over a restart of Home Assistant, where the checks after the start
  decide again. A cloud connection of the same system reads on as before;
- makes no request while neither a cloud connection supplies the system nor
  the system is shown from its local readings, and goes on by itself when one
  does again;
- checks the gateway ID again every hour and after every pause.

If the gateway stops answering altogether, switch the access off under
**Connections**, interrupt the gateway's power for a moment and switch the
access on again.

## Without a cloud account

When adding the
integration, choose **Local access only**, then **iCom gateway**, and enter the
gateway's address (or leave it empty to search, see below), its **gateway ID**
from the sticker and both passwords. No cloud account is used, and nothing is
asked of the cloud. The gateway is recognised by its answers alone: they must
decrypt with both passwords (a gateway that does not offer its ID path is
asked for one other path every iCom gateway answers; a device that refuses
every request is not set up). If the gateway reports a usable ID of its own, it
must be the entered one, otherwise nothing is saved; if it reports none, the
entered ID is kept (`identity_method: entered` in the diagnostics). A gateway
that is set up already is not added a second time. To change the address or a
password later, for example after the private password was set again in the
app, open the access under **Connections** and choose **Change iCom access
data**: the new data are checked by the same rule, and only the address and the
passwords are replaced; the system, its gateway ID and its entities stay.

The system then gets the same devices and entities as with a cloud access, with
the same names and IDs, so a cloud access added later continues them. Adding the
cloud access later (**Connect cloud access** in the entry's options) joins the
system after a comparison of its readings through the running iCom access with
the cloud's; only a clear contradiction refuses (see [adding the cloud
later](source-selection.md#adding-the-cloud-later)). The integration runs its
normal discovery and polling against the gateway's own tree, through the local
access: one request at a time, with the gap, the pauses and the stop described
in [Gentle access](#gentle-access); the access itself then reads only the
gateway's ID. The readings follow the cloud-friendly polling profile (live
values every two minutes, settings and controls every ten minutes, slower values
every 30 minutes or hourly), the default rates of the cloud access for an iCom
gateway as well. The first discovery reads the tree one path after the other and
can take several minutes; the entities appear step by step. While the tree is
being discovered, a change can be refused as busy; try again later. During the
regular readings a change goes first between two reads. Faults come from the
gateway's own list, by the same rules as with the cloud. A single path the
gateway refuses (403, 404) is paused as with the cloud; when the gateway refuses
every reading of a request, among them one it answered before (for example
another device got its address, or the gateway refuses everything for a while),
the cycle fails like one without an answer: the last values stay shown within
their limit, no reading is paused for a day, and the readings come back once the
gateway answers normally again. What only the cloud offers is missing:
recordings (energy history), the firmware update list, the optimised tariff
hours of a heat pump and the cloud's request counters. If the cloud connection
of a system with an iCom access is removed or switched off (#166), the system
continues in the same way, under the same entities. Switched off, the sign-in
stays saved: switching the cloud connection on again keeps the system read
through the local access until the cloud has delivered its first values, then
the cloud takes over the same entities. If the cloud fails or answers only
slowly at that moment, this lasts as long as needed: the access shows *not
reachable* while the cloud fails, the entities keep their local values, and the
fault display stays as it was when the cloud was switched on. A fault that
appears meanwhile is announced by the cloud when it takes over, not a second
time by the local view; one that appears and ends again within the failure is
not announced.

**Why an entity shows no value:** the diagnostics of the entry list
each entity of such a system that is unavailable or unknown under
`views_without_cloud` (`entities_without_value`): the masked path of its
reading and a fixed reason, such as `forbidden` or `not_found` when the
gateway refuses the reading (403, 404), `timeout`, or the code of the
entity's rules for the last answer, for example `error_marker` with
`device_code` `open` for a sensor that is not connected. Each reading of the
gateway has the same `display` and `device_code` in its capability. Never a
value. Tested with simulated answers only.

**Local control.** The system gets the controls a cloud system has
(heating circuit, hot water, numbers, selections and switches), and every
change takes the local way described in [Writing](#writing): read right
before, sent once, done only when a later reading shows the new value. Like its
readings, its changes go only through the local access; there is no cloud to
take over. **Operate appliance** in the options of the integration offers the
same controls; while the local access cannot take a change (starting, paused,
new passwords needed) it says so, also when this begins while the dialog is
open; nothing is sent then. Holiday periods, time programs and the
gateway's own settings are not written; the dialogs for holiday periods and
schedules say that they need the cloud access. The holiday calendar of such a
system shows the holidays of the gateway but offers no change; a change asked
for anyway (for example with the calendar action) is refused with the same
message before any request. Such a system has no choice of **Use
local values for existing entities**: its readings and changes always take
the local access.

## Writing

A change takes the same way as the readings:

- With **Use local values for existing entities** on (the default for an
  iCom access) and the local access ready (running, the gateway recognised, no pause, no new passwords
  needed), a change goes through the local access first; otherwise through the
  cloud first.
- If the cloud is already known to be unusable when you change something
  (paused, rate-limited, waiting for a new sign-in, stopped, or without an
  answer in its last cycle, also for hours), the change goes straight through
  the local access; the cloud is not tried.
- A system without a cloud account writes only through the local access.

**The other way takes over.** If the first way cannot take a change, the other
one takes it over, at most once per change, and only when nothing can have
arrived on the first way: the connection could not be made, the change was
refused before it was sent (a paused or not yet recognised local access, a
failed cloud sign-in), or it was refused clearly (HTTP 4xx such as 403, 404,
405 or 412, a rate limit or a refused sign-in; not 408 or 499). The other way
reads the setting again itself, checks it again and sends the change once; if
the setting already shows the new value, nothing is sent. A change that the
setting itself does not allow (not writable, outside the limits, a mode that
changed) is refused on the first way and never tried on the other.

**Never sent twice.** When the outcome of a change is open (no answer after it
was sent, a connection lost after sending, a server error), it is never sent on
the other way; only reading it back on the same way decides whether it was
applied. A change never goes back and forth between the ways.

**A longer cloud outage.** While the cloud has not answered for two minutes (a
single failed cycle is not enough), while it waits for a new sign-in, is
stopped or paused after a rate limit, and the local access is ready, the
integration reads every
writable setting and the other readings of the heating and hot water circuits
through the local access, apart from those the access reads anyway; one request
at a time, and two minutes of rest after each pass. Each reading counts as soon
as it arrives and stays valid for longer than two passes, so a slow gateway
with many readings leaves no gap. A failed reading counts for the pauses of the
access, and two in a row end the pass. The controls thus stay usable: the
heating circuit, hot water, numbers, selections and switches take changes
through the local access, also for hours. A heating circuit change that the
tariff optimisation locks is refused on the local way as well; if the gateway
does not report the optimisation locally, its last cloud reading decides. If
both ways are unavailable, the controls show as unavailable and a change is
refused without a request, with the cloud's reason. When the cloud answers
again, its readings decide again.

A change through the local access is read from the gateway right before,
checked against what the gateway reports for it (writable, options, limits),
sent once over the home network and only reported as done when a later reading
shows the new value. Its readings go before the access's own reads that wait,
like the change itself, and the time it reserves for its request follows the
gateway's own limits (a read under way, the gap and ten seconds for the
request), not the cloud's. A refusal of the gateway is shown as a refusal; an answer
that does not arrive is decided by reading, never by sending again. The
requests of a change count for the pauses of the access like its own reads:
if the gateway stops answering during a change, the access pauses and the
remaining read-backs are not sent (the change then stays not confirmed), and
from the moment a pause is due no change is sent through the local access. Holiday
periods (also the holiday of a heating circuit on a CAN bus), time programs and
the action **Set gateway clock** always go through the cloud, also while the
cloud does not answer (they are then refused); without a cloud access they are
not written, and the two actions for the gateway clock and the CAN holiday
say that they need a cloud account (with the cloud access switched off: that
it must be switched on). The gateway's own settings (passwords,
firmware, network, clock) are never written through the local access; the
one exception is a new private password on a reset gateway, and only through
its repair (see [After a reset of the gateway](#after-a-reset-of-the-gateway)). The diagnostics count the local
writes (sent, confirmed, not confirmed, refused), the first way of each change
and why it was chosen, each change the other way took over (by direction and
reason), the controls' local readings during a cloud outage, and the ways and
reasons of the last ten changes; never a value, path, address or ID.

## After a reset of the gateway

When the gateway of an access that is already set up answers as one whose
private password was reset (for example after a reset on the system
controller), the local access stops, and Home Assistant shows the repair
**Set a new private password on the iCom gateway**. In it you enter a new
private password twice: 4 to 16 characters (letters, digits and common
special characters, no umlauts); upper and lower case count.

- Right before sending, the gateway is read once more with the key of the
  reset state. Nothing is sent unless that read decrypts, so a private
  password that is set is never changed.
- The new password is sent once (`PUT /gateway/userpassword`, encrypted with
  the key of the reset state), never again on its own. A read with the new
  password then confirms it; only after that is it saved for the local
  access, which starts again with it.
- If the gateway refuses it, does not answer, or the read does not confirm
  it, the repair says so and nothing is saved. An answer that got lost can
  still have set the password: run the connection test, or enter the new
  password via "Change iCom access data".
- The repair is not kept over a restart of Home Assistant; it comes back when
  the access sees the reset state again. A wrong private password (not a
  reset) gives no such repair.
- Other apps that use the gateway locally need the new password too.

This follows the protocol of the gateway; it has not been tried on every
gateway yet.

## Finding the gateway

If you leave the
address empty in the setup, the integration looks for the gateway in the home
network: every device that announces a web interface (mDNS) at a private or
link-local IPv4 address gets one request without any data for the gateway's
own ID (a public, loopback or other special address is never contacted). A device that answers that this
path is missing or refused gets up to three more, for paths every iCom gateway
answers, so a gateway without its own ID path is found as well. Only a device
whose answer decrypts with both passwords counts (also an answer that decrypts
to readable text that is no JSON object); where it reports its own ID, that ID
must be the gateway's. An answer that does not decrypt is tried once more
offline with the private password without spaces at its start and end, and
with an empty one: a gateway that answers only to the empty one has no private
password stored, and the setup says so instead of "no gateway answered". One match is used; several are listed so you can enter the right one.
While a running access is paused because its gateway does not answer, the same
search runs (at most eight checks in ten minutes, each address at most once in
five minutes). The search of the setup ends after about half a minute in
total, so the dialog answers before a proxy in front of Home Assistant ends
the request; the search of a paused access checks devices for at most a
minute. If Home Assistant's mDNS fails, the search ends, and the setup then
says that no gateway answered. After a failed check the setup forms offer the
passwords you typed again (only in that answer, nothing is saved). If the gateway answers at another address, a repair note offers
it; the address is saved only after you confirm it and the gateway is checked
there once more. The note disappears when the gateway answers at its address
again. A fixed address (a reservation in the router) is still recommended.

## Faults

The local access also
reads the gateway's fault list and feeds it into the same fault tracking as the
cloud: the same fault from both is one fault, an entry marked as history stays
history, a current fault the gateway moves to its history ends (and appears
again when it recurs), and while the cloud is unavailable the faults follow the
local list. An empty local list, or a history entry on it, alone never ends a
fault the cloud still reports as current. If the cloud has never delivered an
error list of its own because it refuses it or does not offer it, or that list
no longer exists, the local list decides alone. A cloud list that has only got
no answer so far (for example a server error) still counts while the cloud
reads it again after 15 minutes, one hour and six hours. From the third of
these reads without an answer on, the local list decides alone; the cloud
still reads that list every six hours, and once it answers, it counts again.

## Privacy and security

- Both passwords are stored in the configuration entry of Home Assistant, like
  the tokens of the other connections. They are part of your Home Assistant
  backups. They are never sent anywhere, not even to the gateway: the key for the
  encryption is derived from them in Home Assistant.
- The traffic stays inside your home network. It is plain HTTP on port 80 whose
  content is encrypted with the vendor's own method (AES with a key derived from
  the two passwords); it is not a TLS connection, and the method is the
  vendor's, not mine.
- The vendor's method encrypts the same message the same way every time and
  adds no counter or signature. Someone who can record the traffic in your
  home network can therefore send a recorded command again later, for
  example switching hot water on, without knowing the passwords. This lies in
  the method, not in the integration. If that matters to you, keep the
  gateway in a separate network (VLAN), or turn **Use local values for
  existing entities** off, so that changes go through the cloud first.
- The diagnostics of the integration name counts, ages and fixed codes. They
  never contain a password, a key, an address or a gateway ID or serial number.
- The access writes only settings of the system, when a change takes the local
  way (see [Writing](#writing)), and never the gateway's own settings
  (passwords, firmware, network, clock), except a new private password on a
  reset gateway through its repair.

## What the dialog and the status say

| Text | Meaning |
|---|---|
| The gateway did not answer | No connection within the time limit, or the device at the address refused the check otherwise (for example HTTP 400 or 410, perhaps another device); check the address and port 80. |
| The answer could not be decrypted | One of the two passwords is wrong, or one was changed in the device app. Most often the private password differs from the one the gateway has; check it in the app where you set it, or set it again as described in [What it needs](#what-it-needs), preferably in the old device app (pairing in the current app does not always set it on the gateway). |
| No private password stored | The gateway answers as one whose private password was reset. Set a new one: the current app (HomeCom Easy, MyBuderus) asks for it while you pair the gateway, or use the old device app (phone in the same Wi-Fi as the gateway). Then try again. The connection test of an existing access names this too; an access that is already set up offers the repair **Set a new private password on the iCom gateway** (see [After a reset of the gateway](#after-a-reset-of-the-gateway)). |
| The gateway is busy | It answered with an overload message, its own ID path answered with a server error, a request timeout (HTTP 408) or an empty answer, or every path of the check failed with a server error, a request timeout or an empty answer (one such path outweighs a refusal of the others); try again later. |
| Not the gateway of the selected system | The gateway's own ID is not the cloud's, and its values clearly contradict the cloud's (another version, type or brand, or a live value far off). For a system without a cloud account: the gateway at this address reports a usable ID of its own that is not the system's gateway ID. |
| The ID could not be stored | The gateway was recognised, but its ID could not be kept in a usable form. Nothing was changed; please report it. |
| Another gateway ID than the one entered | Setup without a cloud account: the gateway at this address reports a usable ID of its own that is not the entered one. Check the gateway ID and the address. |
| A device answers, but it was not recognised as an iCom gateway | A device at this address refuses every request of the check, so no answer decrypts (for example a router or a camera got that address). Check the address. Nothing was saved. |
| iCom gateway does not answer as expected at its address (repair note) | A running access was refused at its address in three checks in a row (for example HTTP 400 or 410). Check the address or the passwords via **Change iCom access data**; the note disappears once the gateway is recognised again. |
| No gateway answered with these passwords | The search found no device whose answer decrypts with both passwords. Check them, or enter the address. |
| More than one gateway answered | The search found several gateways that answer with these passwords; enter the address of the right one. |
| This access reads the whole system at fixed intervals | Access menu of a system read in full through the local access (without a cloud account, or with the cloud access switched off). The counts there and on the page **Local polling frequency and status** are those of the system; its fixed intervals apply, and the page offers no interval (#166). |

## Going back to 0.9.2

Version 0.9.2 does not know the local iCom access. It takes it for
the access of a K40 gateway without a token and does not load the whole
entry, including its cloud access. Before you go back, remove the iCom access
under **Configure → Connections** (open the access, **Remove access**), or
restore the backup made before the update after switching. An entry with
only the iCom access cannot be used with 0.9.2.

## Reporting

The protocol is implemented from public descriptions. If something does not
work as described, please tell me in an
[issue](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues)
or in [Share your installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81)
what happened, with the diagnostics of the entry attached (**⋮** next to the
entry under "Hubs" → **Download diagnostics**; the file name starts with
`config_entry-`; the diagnostics of a single device do not contain the paths
and the local access). Helpful in
such a report: whether the setup's ID check passes (and by which way, see
`identity_method` in the diagnostics), which values are shown, and how
long the gateway runs without a hang; whether a change takes the expected way
(see the diagnostics); for a system without a cloud account also how long the
first discovery takes and whether a local change works.

## Not included

Writing holiday periods, time programs and the gateway clock through the local
access, a choice to keep changes on one way only, recordings
and the firmware update list without the cloud, the gateway's cloud (XMPP)
connection and gateways without a local interface.

**Changing the gateway's private password, or setting it for a new access.**
Only a reset gateway of an access that is already set up gets a new one from
Home Assistant (see [After a reset of the gateway](#after-a-reset-of-the-gateway)).
Otherwise set it in the app as described in [What it needs](#what-it-needs): preferably in the old device app
(for example MyDevice, EasyRemote or IVT Anywhere) with the phone in the same
Wi-Fi as the gateway, or while you pair the gateway in the current app, which
does not always set it on the gateway. The password is
also used by the gateway's cloud connection and by other apps, so a failed
change could cut that connection.
