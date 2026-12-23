# PointT wallboxes

<!-- site:en -->

## English

I added support for wallboxes on gateways reported as `commodule` or
`commodule2`. It uses the existing PointT account and HTTPS
transport, with a separate parser for wallbox objects. It does not use the
additional-device MQTT connection. A device must be returned by the account
and selected in the integration. Retail names alone do not establish support.

The implemented scope is charge point `cp0`. I have not established discovery of
additional charge points or a complete list of compatible retail models. The
selected gateway retains its device identifier; the nine sensors below use
stable IDs. Existing heating entities and user settings are preserved.

| Reading | Interpretation |
| --- | --- |
| Charging state | Eleven known reported states, kept distinct. A vehicle pause does not prove a full battery. Unknown codes stay unknown. |
| Charging power | First component of `telemetry.meter` (reported in W), converted to kW. |
| Reported charged energy | Last component of `telemetry.meter`, reported in kWh. No accumulation or long-term statistics state class. |
| Total charged energy | `telemetry.energyTotal`, the wallbox's own lifetime counter in kWh, with the state class *total increasing* for the Energy dashboard. On a Power Charge 7000i S (software 5.3.0) it matched the total in the wallbox app (4,601.98 kWh against 4,602 kWh) and rose for eleven weeks without a drop. |
| Active charging time | Reported `activeChargingTime` in minutes, without local extrapolation; as a JSON number, as text or as a whole decimal (`45.0`). |
| Reported current limit | `telemetry.limit` in A. This is a limit, not measured current; the separate control **Charging current limit** changes it. |
| Charging start | Reported `chargingStart`; a time without a UTC offset is Home Assistant's local time, like the times of the charge log. |
| Wallbox role | `conf.wallboxMode`: standalone, leader or follower. This is not the charging strategy. |
| Hardware current limit | `info.hwCurrentLimit` in A, read-only diagnostic sensor. |

Missing, malformed, negative and non-finite numbers do not become zero. The
energy counter may drop between reports without being added to a synthetic
total. Its exact session/reset scope still needs device confirmation, so it
is not offered as a lifetime energy meter for the Energy dashboard; that is
**Total charged energy**.

A **Total charged energy** value of exactly 0, a value above one billion kWh
and a value too large to convert are read as unknown, not as a counter value:
a counter that dropped to 0 for one reading and came back would be added by
Home Assistant as a jump of its whole value. Only **Total charged energy** is
meant for the Energy dashboard; the reported charged energy and the optional
charging history values are single sessions and monthly sums and have no
statistics class. It is confirmed on one wallbox only; how the counter
behaves after a software update or a device replacement is not known.

I read three object endpoints under `rest/v1/cp0`: `telemetry`, `conf` and
`info`. Telemetry follows the 60-second standard or 120-second cloud-friendly
interval. Configuration is read every 5 or 10 minutes; information every 15
or 30 minutes. Home Assistant can start a scheduled poll up to one second
before the exact section deadline; that section is then still read, so a
scheduled telemetry poll is not skipped. This tolerance never ends an error or
rate-limit pause early. Setup makes at most three logical reads per wallbox.
The shared transport retains its bounded read retries, token refresh and account-wide
rate-limit brake. Diagnostics create no extra requests.

A local 403, 404, 406 or malformed object withdraws only that section. It is
retried at its regular interval. Authentication, connection, service and
rate-limit failures stop the wallbox cycle. Over a short blip (no connection,
timeout, server error, request limit) the entities keep showing their last
objects and single values while at most three cycles in a row failed and the
outage began less than five minutes ago; a change is refused during that time
and nothing is sent. After that, and at once after a rejected sign-in, a
stopped source, an unexpected error or a 403/404/406 answer, the readings are
withdrawn (see [a short cloud blip](reading-validity.md#a-short-cloud-blip);
expected, untested on a real installation).
Authentication requests reauthentication. A temporarily unavailable wallbox
does not prevent a mixed heating account from loading. Readings expire after
twice their section interval; this measures response freshness, not a
guarantee that an upstream service has uncached device data. Polls are
serialized, and recovery updates the same entities without a restart.

The diagnostics expose section intervals, freshness and valid/invalid field
counts. They omit readings, dates, gateway and device identifiers, account data,
labels, serial numbers and unknown text. Product and software information are
used only in the ordinary HA device information.

### Shared cloud connection

The wallbox shares sign-in, the account-wide pause, request counting and the
limit on parallel requests with the heating sources of the same account, and
keeps its own polling per section. A slow wallbox does not hold up heating
discovery or the supplementary startup reads. When a source is stopped, its
readings become unavailable at once, pending polls are cancelled and late
replies are discarded. A new sign-in must confirm every assigned gateway,
including disabled wallboxes.

### Remaining work

The implementation has synthetic protocol, HTTP and Home Assistant tests. On a
real wallbox, an owner checked the lifetime energy counter and the charging
history on a Power Charge 7000i S (see above and below). Other models,
displayed values, cloud response freshness and energy resets still need that
comparison.

The controls described below are expected to work but are untested on a
real wallbox: they were checked only with simulated data in automated tests.
Feedback from wallbox owners is very welcome.

### Controls and additional readings

A wallbox can also be operated. I could not test the functions and their rules
on a wallbox: expected, untested on a real wallbox. The charging controls
(start, pause, charging current limit, boost, charging strategy and the charging
mode of older software) are **enabled by default**; every other control (load
management, phase limits, lock, access protection, name, prices, solar
supplement) stays **disabled by default**; enable only what you need.

| Entity | Type | What it does | Exists when |
| --- | --- | --- | --- |
| Start charging | button | `cmd/start` | the wallbox reports its software version |
| Pause charging | button | `cmd/pause` | as above |
| Charging current limit | number (A) | `cmd/limit`, 6 A up to the hardware current limit, whole amperes | the hardware current limit is 6 to 63 A |
| Boost | switch | `cmd/force/limit` with the hardware current limit, off with `cmd/force/limitReset` | software 4.0.0 or newer and `telemetry/forceActive` answers |
| Charging mode (software older than 4.0.0) | select | manual, boost, solar; see below | software older than 4.0.0 and `telemetry/forceActive` answers |
| Charging mode | select | `conf/chargingStrategy`: normal (`default`) or solar (`solar-eco`) | software 4.0.0, writable, an external meter is reported, the wallbox runs standalone (not as leader or follower of a group) |
| Grid supplement for solar charging, Maximum grid supplement, Minimum solar surplus | switch, number (W) | `conf/solarSurplus/*`; 0 to 11 000 W and 0 to 5 000 W in steps of 100 W | software 5.1.0, writable, external meter |
| Prefer home battery | switch | `conf/strategy/powerOffset`: on = -100, off = 0; another value shows as unknown | software 5.0.0, writable, external meter |
| Solar filter time | number (s) | `conf/strategy/filterTime`, 5 to 600 s | as above |
| Current limiter, Power limiter, Current limit phase L1/L2/L3, Power limit | switch, number | `conf/overloadProtection/*`; phases 16 A up to the maximum current the external meter reports (63 A without it; below 16 A nothing can be set), sent as the whole list of three; power 5 000 W up to 3 × 230 V × the meter's maximum current (43 000 W without it) | software 5.0.0, all four values writable, a connected external meter, a reported brand that has the function |
| Wallbox locked | switch | `conf/locked` | writable |
| Require authentication | switch | `conf/auth`: on = a charge starts only after authentication (card or app), off = anyone can charge | writable |
| RFID lock | switch | `conf/rfid/secure`: the RFID lock of the wallbox, on or off | writable |
| Display name | text | `conf/label`, 1 to 32 printable characters | writable |
| Electricity price, Feed-in tariff | number | `conf/price`, `conf/feedinPrice`, 0 to 100 in steps of 0.01 | writable, the wallbox runs standalone (not as leader or follower of a group); the feed-in tariff also needs software 5.0.0 and a connected meter |

A reported range or step of a value (`minValue`, `maxValue`, `stepSize`)
narrows the ranges above; a value outside or between the steps is refused,
never rounded.

The integration writes the electricity price without a currency. Set the
currency once in the HomeCom Easy or MyBuderus app; otherwise the app shows
the costs without a currency sign. Charging and billing are not affected.

Additional readings: **External meter** (disconnected, connected, error;
enabled), **Limited by** (the reported limiting source; enabled; a
telemetry without the field shows "None", an empty or unknown text stays
unknown), **Energy manager** (enabled; where the telemetry object lacks
`emStatus`, the single value `telemetry/emStatus` is read instead, software
4.0.0 or newer, and a wallbox that does not answer it is not asked again),
**Grid-friendly charging configured** and **active**, **Relays available**
and **Authentication required** (enabled, from the objects already read),
and, disabled by default, **Boost active**, **Grid-friendly input active**,
**External meter maximum current**, **Currency symbol**, **RFID lock active**
(the reading of `conf/rfid/secure`), **Brand** (`info/brand`) and **Gateway
brand** (`/gateway/brand`, read like the connection states below). All are
diagnostic entities; unknown codes stay unknown.

**Solar surplus** (disabled by default) is derived from the charging state:
*available* while a vehicle prepares, charges, is limited or paused by the
vehicle; *not available* while initializing, available without a vehicle,
faulted, authenticated, switching phases or paused by the station; unknown
without a state and while the wallbox is locked. It needs no request of its
own.

**Further fields of the objects** become disabled diagnostic entities once
the wallbox sends them, shown as reported (a short text, a number or on/off;
their meaning is not documented): from the telemetry **Reported
temperature**, **Charge permission**, **Phases** and **Meter source**; from
the configuration **Light**; from the information **Connected phases** (0 to
3), **MID meter available**, **MID meter expiry date**, **RFID reader
available**, **Powerline (PLC) available**, **Serial number**, part number,
serial number and manufacturing date of the two boards (**HCB …**, **HMI
…**) and **External meter product**, **manufacturer** and **software
version**. The serial numbers are entities only and never reach the
diagnostics; the serial numbers of the MID meter and of the external meter
are not read at all.

**Wi-Fi state** and **LAN state** (disabled diagnostic sensors) show the
connection state the wallbox gateway reports (`/gateway/wifi/state`,
`/gateway/eth0/state`) as text. Only these two paths are read; network
names, MAC addresses and identifiers of the gateway are not read. Each path
is asked once after setup; a path that does not answer creates no sensor.
While a sensor is enabled, its state is read again in the information
interval (15 or 30 minutes). Expected, untested on a real wallbox; the values
a wallbox reports there are not known yet.

**Grid-friendly charging configured** and **Relays available** are read as
single values (`info/paragraph14a`, `info/relaisAvailable`, software 5.1.0
or newer), so they also appear on a wallbox whose info object does not report
them; the info fields stay the fallback. On/off, true/false and a boolean are
accepted, anything else stays unknown (expected, untested on a real wallbox).

**Rules for every change:**

- Nothing is sent while the cloud is paused, rate limited or unreachable,
  or while sign-in is needed.
- Right before sending, the integration reads the wallbox again
  (`telemetry`, `conf`, `info` and the value itself). If the state no
  longer allows the change, nothing is sent.
- A setting is written only when the wallbox reports it `writeable`, not
  when it reports `available: false`, and not when it reports `used:
  false`.
- Exactly one request per action, never repeated, also not after a timeout.
  The integration then reads every two seconds for up to twenty seconds. If
  the new state does not show, the action is reported as not confirmed; the
  wallbox may still apply it.
- Commands keep five seconds apart. No change runs
  while the wallbox is being read.
- Start is offered only while the vehicle is plugged in and waiting
  (`Preparing`, paused by the vehicle, or paused by the station for a
  limiting source a start may end); pause only while charging.
- A follower in a load-management group takes no command; a leader only
  start, pause and the charging current. While an energy manager controls
  the wallbox, current, boost, charging mode, solar, overload and price
  settings are refused.
- The charging current can be changed only in normal mode, not during a
  boost and not while a group's load management limits the wallbox.
- Back to normal mode from solar while boost is on first ends the boost
  (`cmd/force/limitReset`, confirmed by reading) and five seconds later sets
  the charging strategy `default`. If that second step fails, a message says
  that boost has ended but the wallbox still charges by solar; nothing is
  undone. A command sent less than five seconds before refuses the change
  unsent. When the strategy is already normal, nothing is sent.
- No extra steps happen on their own: no current limit is set after a
  start (below 6 A the start is refused with a message), and a power limit
  below 5 000 W is not raised automatically.
- Access protection: **Require authentication** and **RFID lock** are
  disabled by default and change only these two settings, each confirmed by
  reading. Switching them off can let anyone charge at the wallbox; before
  switching **RFID lock** on, check in the app which cards are taught in.
  Cards, their names and teaching a card in stay in the app and are not part
  of the integration. The charge log and energy history
  are read only if you switch on **Read charging history** (see below); even
  then no card, user or authentication names are read.

**Boost warning:** boost charges with the full hardware current limit (up
to about 11 kW or more). Without overload protection, this may exceed the
reserve of the house connection. Enable the boost switch only if the
installation is designed for it.

**Software older than 4.0.0:** there boost is a charging mode of its own.
Such a wallbox gets the selection **Charging mode** (enabled by default)
with manual, boost and, with a connected external meter and a writable
`conf/chargingStrategy`, solar charging; while the wallbox charges by solar,
solar stays listed and shown, but a change from there also needs the writable
strategy. The boost switch and the mode selection described above stay away. The shown mode is boost while
`telemetry/forceActive` is on, otherwise solar with a connected meter and the
strategy `solar-eco`, otherwise manual. A change sends these requests, one
after the other, each confirmed by reading before the next one and at least
five seconds apart:

| Change | Requests |
| --- | --- |
| Manual → boost | `info` read again, `cmd/force/limit` with the hardware current limit |
| Boost → manual | `cmd/force/limitReset`, then `cmd/limit` with the current the telemetry reports |
| Manual → solar | `conf/chargingStrategy` = `solar-eco` |
| Solar → manual | `conf/chargingStrategy` = `default`, then `cmd/limit` as above |
| Boost → solar | `cmd/force/limitReset`, then `conf/chargingStrategy` = `solar-eco` |
| Solar → boost | `conf/chargingStrategy` = `default`, then `cmd/force/limit` as above |

Without a usable hardware current limit, boost is refused before anything is
sent. When the telemetry reports no whole current of 6 to 63 A, the last
`cmd/limit` is left out and a message says so. When a later step fails, the
message says that the first step was confirmed and the wallbox now charges in
manual mode; nothing is undone automatically. While an energy manager
controls the wallbox, the mode cannot be changed. The boost warning above
applies here as well. Expected, untested on a real wallbox.

**Authentication:** a wallbox that requires authentication (`conf.auth`
on) starts only after an `authenticate` command. The integration sends it
only when allowed under **Configure → Wallbox** (off by default). With
software 5.1.0 or newer a start then sends `authenticate` and, five
seconds later, `start`; with older software it sends `start` alone. After
an `authenticate` only "Charging" or "Limited" confirms the start
("Authenticated" alone may come from the authentication).
Without a known software version nothing is sent. If the
authentication is refused or unclear, no start is sent. The
optional authentication name is the name the vendor app uses; it stays in
the entry options and never appears in diagnostics.

**Settings per wallbox:** authentication before a start, the
authentication name and **Read charging history** apply to one wallbox
only. With more than one wallbox, **Configure → Wallbox** first asks which
wallbox, then shows the same form for it; with a single wallbox the form
opens directly. Either way the form saves the settings of that wallbox,
kept in the entry options under an opaque key (never the wallbox ID). A
wallbox added later starts with the defaults (all off), not with the
settings of another wallbox. **Update from 0.9.3 or older:** the settings
saved so far go once, at the first start, to each wallbox the entry
already had; a wallbox that is new at that start gets the defaults. After a
way back to 0.9.3, set the wallbox settings there again (0.9.3 reads them
only from the entry); the next update takes those over, they win over
the settings kept from the first update. Like
the authentication name, these settings never appear in the diagnostics.
Tested with simulated wallboxes only.

**Refusals:** a command or setting the wallbox refuses with a client
error (HTTP 4xx) shows the message that the change was refused and nothing
was changed; it is not read back and never sent again.

**Single values and requests:** after setup the integration asks each
single value once (at most four per polling cycle) to learn whether it
exists and is writable. A value answered with 403, 404 or 406 is not asked
again until the wallbox reports new software or the integration starts
again. Any other refusal (such as 428 after a new
pairing or 423 after a changed device password, which concern the whole
gateway) and an unusable answer are asked again in the next configuration
interval, and a value already known keeps its control meanwhile; the same
holds for the two connection states in the information interval. Afterwards only values that an enabled entity shows are read again,
in the configuration interval (5 or 10 minutes). With the default
entities that is the external meter state and, where they answer, the two
single values of grid-friendly charging and relays.

The diagnostics list the single values by path (known, writable, refused,
retrying, polled), whether the firmware is known, and counters of the write
outcomes, never their values, names, labels, brands or prices. They also
list the names, never the values, of fields in the three objects that the
integration does not read (`unknown_field_names` per object, plain tokens
only, at most 64 each), so that an answer of a wallbox can be compared with
what is read.

### Charging history (opt-in)

Under **Configure → Wallbox** there is the option **Read charging history**
(off by default). Off, nothing is requested and no entity is created. On, the
integration reads about every 30 minutes (60 minutes in the cloud-friendly
profile) the charge log of the last 35 days and the energy history of the
current month: two requests per wallbox and period, each sent once and not
repeated. A 403, 404 or 406 answer is not asked again until the wallbox reports
new software or the integration starts again (the energy history is expected
from software 5.0.0). Six sensors (and the disabled sensor **Last session
cost**) appear once the first answer is in:

| Sensor | Meaning |
| --- | --- |
| Last session start, Last session end | `begin` and `end` of the newest finished session of the charge log; a time without an offset is taken as local time of Home Assistant, a session that ends in the future (wrong clock of the wallbox) is ignored |
| Last session charging time | `chargingDuration` of that session, in seconds, displayed in minutes |
| Last session energy | `energy` of that session in kWh (confirmed on a Power Charge 7000i S); an entry that names its unit is converted from Wh or kWh, any other unit leaves the value unknown |
| Charged from grid this month, Charged from solar this month | sum of the samples of `gridEnergy` and `solarEnergy` from the first of the month until now, in kWh (a unit of Wh or kWh is accepted, anything else leaves the value unknown) |

Only these fields are read from the answers. Authentication names, card and
user data, meter serial numbers and session identifiers are neither read nor
stored, logged or put into the diagnostics. The diagnostics show whether each
part is fresh, its error category, request counts and the names, never the
values, of the other fields of a charge log entry (`chargelog_field_names`,
plain tokens only, at most 64). The cost of a session is read from
`cost.total` with its currency from `cost.currency`: the disabled sensor
**Last session cost** shows the cost of the newest session in that currency
(the configured currency symbol when a session names none). Switching the
option off forgets the values at once; the sensors then stay as unavailable.
A user confirmed the paths and the meaning of the fields on a Power Charge 7000i S (discussion #111): both parts were fresh without errors; the energy of the last session (15.78 kWh) equals the rise of the wallbox's lifetime counter in that session, and its end matches start plus charging time, so the unit (kWh) and the time zone of the times are right; the monthly sum from the grid (221.69 kWh) equals the rise of the lifetime counter since the first of the month. The monthly solar sum showed 0.0, plausible without an external meter and not further verified. **Expected, not yet confirmed**: the date format of the query on other software versions and the aggregation of the solar samples. An answer larger than 2 MiB is refused and shows as an invalid answer in the diagnostics.

### Charge log action (opt-in)

With **Read charging history** switched on, the action **Get wallbox charge
log** (`bosch_buderus_heating.get_wallbox_charge_log`, **Device**: the
wallbox device) answers with the charging sessions of a chosen period: `start` and
`end` as dates (local time of Home Assistant), at most six months; without
them the last 30 days up to today. Each call sends exactly one request
(`cp0/chargelog`), not repeated. A longer period, an end before the start, a
period that would reach beyond the first or the last day of the calendar
(year 1, 31 December 9999) or the option switched off are refused without a
request. Each session holds
`start`, `end`, `duration_seconds`, `energy_kwh`, `average_power_kw`
(calculated: energy / (charging time / 3600); empty without a charging time),
`cost` and `currency` (empty when the session reports none; the answer's
`currency` is that of the newest session, else the configured one),
oldest first, at most 2,000 (`truncated` says when the answer had more). Card,
user and authentication data, session identifiers and meter serial numbers are
never included. Expected, untested on a real wallbox.

```yaml
action: bosch_buderus_heating.get_wallbox_charge_log
data:
  device_id: <device ID of the wallbox>
  start: "2026-10-01"
  end: "2026-10-31"
response_variable: charge_log
```

<!-- site:de -->

## Deutsch

Ich habe eine Anbindung für Wallboxen an den gemeldeten Gatewaytypen
`commodule` und `commodule2` ergänzt. Sie nutzt den vorhandenen
PointT-Zugang und dessen HTTPS-Übertragung mit einem eigenen Parser für
Wallbox-Objekte.
Das Gerät muss im Konto gemeldet und in der Integration ausgewählt sein.
Ein Verkaufsname allein reicht für die Zuordnung nicht aus. Der zusätzliche
MQTT-Zugang wird hierfür nicht verwendet.

Der Umfang ist auf `cp0` begrenzt. Weitere Ladepunkte und eine vollständige
Liste kompatibler Verkaufsmodelle sind noch nicht belegt. Die Gerätekennung
bleibt erhalten. Die neun Sensoren unten haben stabile IDs; bestehende
Heizungsentitäten und Benutzereinstellungen bleiben bestehen.

| Anzeige | Bedeutung |
| --- | --- |
| Ladezustand | Elf bekannte Zustände bleiben getrennt. Eine Pause durch das Fahrzeug bedeutet nicht automatisch einen vollen Akku. Unbekannte Codes bleiben unbekannt. |
| Ladeleistung | Erster Bestandteil von `telemetry.meter` (in W gemeldet), nach kW umgerechnet. |
| Gemeldete geladene Energie | Letzter Bestandteil von `telemetry.meter`, in kWh gemeldet. Keine Aufsummierung und keine Statistikklasse für Langzeitwerte. |
| Insgesamt geladene Energie | `telemetry.energyTotal`, der eigene Gesamtzähler der Wallbox in kWh, mit der Statistikklasse *total increasing* für das Energie-Dashboard. Bei einer Power Charge 7000i S (Software 5.3.0) stimmte er mit der Summe in der Wallbox-App überein (4.601,98 kWh gegenüber 4.602 kWh) und stieg elf Wochen ohne Rückgang. |
| Aktive Ladezeit | Gemeldete Minuten aus `activeChargingTime`, ohne eigene Hochrechnung; als JSON-Zahl, als Text oder als ganze Dezimalzahl (`45.0`). |
| Gemeldete Stromgrenze | `telemetry.limit` in A. Eine Grenze, kein gemessener Strom; geändert wird sie über die eigene Entität **Ladestrom-Grenze**. |
| Ladebeginn | `chargingStart`; eine Zeit ohne UTC-Versatz gilt als Ortszeit von Home Assistant, wie die Zeiten des Ladeprotokolls. |
| Rolle im Wallbox-Verbund | `conf.wallboxMode`: eigenständig, führend oder folgend. Keine Ladestrategie. |
| Hardware-Stromgrenze | `info.hwCurrentLimit` in A als Diagnoseanzeige. |

Fehlende, ungültige, negative oder nicht endliche Zahlen werden nicht als
null dargestellt. Ein sinkender Energiewert wird nicht zu einem eigenen
Gesamtzähler addiert. Wann genau der Wert zurückgesetzt wird, muss noch am
Gerät geprüft werden. Deshalb ist er kein Gesamtzähler für das
Energie-Dashboard; das ist **Insgesamt geladene Energie**.

Ein Wert von **Insgesamt geladene Energie** von genau 0, ein Wert über einer
Milliarde kWh und ein Wert, der zu groß zum Umrechnen ist, gelten als
unbekannt und nicht als Zählerstand: Fiele der Zähler für eine Meldung auf 0
und käme dann zurück, würde Home Assistant das als Sprung um den ganzen Wert
addieren. Nur **Insgesamt geladene Energie** ist für das Energie-Dashboard
gedacht; die gemeldete geladene Energie und die optionalen Werte des
Ladeverlaufs sind einzelne Ladevorgänge und Monatssummen und haben keine
Statistikklasse. Belegt ist der Zähler nur auf einer Wallbox; wie er sich nach
einem Software-Update oder einem Gerätetausch verhält, ist nicht bekannt.

Die drei Objektabfragen unter `rest/v1/cp0` betreffen `telemetry`, `conf` und
`info`. Telemetrie wird je nach Abfrageprofil alle 60 oder 120 Sekunden
gelesen, Konfiguration alle 5 oder 10 Minuten und Geräteinformation alle 15
oder 30 Minuten. Startet Home Assistant einen geplanten Abruf bis zu einer
Sekunde vor dem genauen Termin, wird der Abschnitt trotzdem gelesen; ein
geplanter Telemetrieabruf fällt dadurch nicht aus. Fehler- und
Anfragelimitpausen enden dadurch nicht früher. Beim Start gibt es höchstens
drei logische Abfragen pro Wallbox. Begrenzte HTTP-Lesewiederholungen,
Token-Erneuerung und die gemeinsame Kontosperre bei Anfragelimits bleiben
erhalten. Die Diagnose fragt nichts zusätzlich ab.

403, 404, 406 und fehlerhafte Objekte betreffen nur ihren Abschnitt. Beim
nächsten regulären Termin wird dieser erneut geprüft. Anmelde-, Verbindungs-,
Dienst- und Anfragelimitfehler beenden den Wallbox-Durchlauf. Bei einer kurzen
Störung (keine Verbindung, Zeitüberschreitung, Serverfehler, Anfragelimit)
zeigen die Entitäten ihre letzten Objekte und Einzelwerte weiter, solange
höchstens drei Durchläufe in Folge scheiterten und der Ausfall weniger als fünf
Minuten zurückliegt; eine Änderung wird in dieser Zeit abgelehnt und nichts
gesendet. Danach, und sofort bei abgelehnter Anmeldung, gestoppter Quelle,
unerwartetem Fehler oder einer 403/404/406-Antwort, sind die Anzeigen
unverfügbar (siehe [kurze
Cloud-Störung](reading-validity.de.md#ein-kurzer-cloud-aussetzer); erwartet, ungetestet an
einer echten Anlage). Anmeldefehler lösen eine erneute Anmeldung aus. Eine
vorübergehend nicht erreichbare Wallbox verhindert nicht das Laden eines
gemischten Kontos mit Heizung. Nach zweimal dem jeweiligen Abfrageintervall
gelten Antworten als veraltet. Das beschreibt den Empfang der Antwort und
beweist nicht, dass der vorgeschaltete Dienst ungepufferte Gerätedaten liefert.
Abfragen laufen nacheinander. Nach einer Erholung werden dieselben Entitäten
ohne Neustart aktualisiert.

Die Diagnose enthält Intervalle, Aktualität und Zähler gültiger oder ungültiger
Felder. Messwerte, Datumsangaben, Kennungen, Kontodaten, Namen, Seriennummern
und unbekannte Texte bleiben ausgeschlossen. Produkt und Software erscheinen
ausschließlich in der gewöhnlichen HA-Geräteinformation.

### Gemeinsame Cloud-Verbindung

Die Wallbox teilt Anmeldung, Kontosperre, Anfragezählung und die Begrenzung
gleichzeitiger Anfragen mit den Heizungsquellen desselben Kontos und behält ihre
eigene Abfrage je Abschnitt. Eine langsame Wallbox hält weder die
Heizungs-Discovery noch die ergänzenden Abfragen beim Start auf. Wird eine
Quelle beendet, sind ihre Anzeigen sofort nicht verfügbar, ausstehende Abfragen
werden abgebrochen und späte Antworten verworfen. Eine erneute Anmeldung muss
jedes zugeordnete Gateway bestätigen, auch deaktivierte Wallboxen.

### Noch offen

Protokoll, HTTP-Zugang und HA-Einbindung werden mit synthetischen Antworten
geprüft. An einer echten Wallbox hat ein Besitzer den Gesamtzähler und den
Ladeverlauf an einer Power Charge 7000i S geprüft (siehe oben und unten).
Andere Modelle, Anzeigen, Aktualität der Cloud-Antworten und Rücksetzungen der
Energie benötigen noch Praxisbestätigung.

Die unten beschriebenen Bedienfunktionen sollten funktionieren, sind an
einer echten Wallbox aber ungetestet: Sie wurden nur mit simulierten Daten in
automatisierten Tests geprüft. Über Rückmeldungen von Wallbox-Besitzern freue
ich mich.

### Bedienung und zusätzliche Anzeigen

Eine Wallbox lässt sich auch bedienen. Funktionen und Regeln konnte ich an
keiner Wallbox prüfen: erwartet, ungetestet an einer echten Wallbox. Die
Bedienelemente zum Laden (Start, Pause, Ladestrom-Grenze, Boost, Ladestrategie
und die Ladebetriebsart älterer Software) sind **standardmäßig aktiviert**; alle
übrigen (Lastmanagement, Phasengrenzen, Sperre, Zugangsschutz, Name, Preise,
Solar-Zuschuss) bleiben **standardmäßig deaktiviert**; bitte nur aktivieren,
was gebraucht wird.

| Entität | Typ | Wirkung | Entsteht, wenn |
| --- | --- | --- | --- |
| Ladevorgang starten | Taste | `cmd/start` | die Wallbox ihre Softwareversion meldet |
| Ladevorgang pausieren | Taste | `cmd/pause` | wie oben |
| Ladestrom-Grenze | Zahl (A) | `cmd/limit`, 6 A bis zur Hardware-Stromgrenze, ganze Ampere | die Hardware-Stromgrenze 6 bis 63 A beträgt |
| Boost | Schalter | `cmd/force/limit` mit der Hardware-Stromgrenze, aus mit `cmd/force/limitReset` | Software 4.0.0 oder neuer und `telemetry/forceActive` antwortet |
| Ladebetriebsart (Software älter als 4.0.0) | Auswahl | Manuell, Boost, Solar; siehe unten | Software älter als 4.0.0 und `telemetry/forceActive` antwortet |
| Ladebetriebsart | Auswahl | `conf/chargingStrategy`: normal (`default`) oder Solar (`solar-eco`) | Software 4.0.0, schreibbar, ein externer Zähler wird gemeldet, die Wallbox arbeitet eigenständig (nicht führend oder folgend in einem Verbund) |
| Netzzuschuss beim Solarladen, Höchstleistung Netzzuschuss, Mindest-Solarüberschuss | Schalter, Zahl (W) | `conf/solarSurplus/*`; 0 bis 11 000 W und 0 bis 5 000 W in Schritten von 100 W | Software 5.1.0, schreibbar, externer Zähler |
| Heimspeicher bevorzugen | Schalter | `conf/strategy/powerOffset`: an = -100, aus = 0; andere Werte erscheinen als unbekannt | Software 5.0.0, schreibbar, externer Zähler |
| Solar-Filterzeit | Zahl (s) | `conf/strategy/filterTime`, 5 bis 600 s | wie oben |
| Strombegrenzer, Leistungsbegrenzer, Stromgrenze Phase L1/L2/L3, Leistungsgrenze | Schalter, Zahl | `conf/overloadProtection/*`; Phasen 16 A bis zum Höchststrom, den der externe Zähler meldet (ohne Angabe 63 A; unter 16 A lässt sich nichts einstellen), immer als ganze Liste aus drei Werten gesendet; Leistung 5 000 W bis 3 × 230 V × Höchststrom des Zählers (ohne Angabe 43 000 W) | Software 5.0.0, alle vier Werte schreibbar, ein verbundener externer Zähler, eine gemeldete Marke, die die Funktion hat |
| Wallbox gesperrt | Schalter | `conf/locked` | schreibbar |
| Authentifizierung verlangen | Schalter | `conf/auth`: an = ein Ladevorgang startet erst nach einer Authentifizierung (Karte oder App), aus = jeder kann laden | schreibbar |
| RFID-Sperre | Schalter | `conf/rfid/secure`: die RFID-Sperre der Wallbox, an oder aus | schreibbar |
| Anzeigename | Text | `conf/label`, 1 bis 32 druckbare Zeichen | schreibbar |
| Strompreis, Einspeisevergütung | Zahl | `conf/price`, `conf/feedinPrice`, 0 bis 100 in Schritten von 0,01 | schreibbar, die Wallbox arbeitet eigenständig (nicht führend oder folgend in einem Verbund); die Einspeisevergütung zusätzlich mit Software 5.0.0 und verbundenem Zähler |

Meldet ein Wert eigene Grenzen oder Schritte (`minValue`, `maxValue`,
`stepSize`), engen sie die Bereiche oben ein; Werte außerhalb oder zwischen
den Schritten werden abgelehnt, nie gerundet.

Die Integration schreibt den Strompreis ohne Währung. Lege die Währung einmal
in der App HomeCom Easy oder MyBuderus fest; sonst zeigt die App die Kosten
ohne Währungszeichen. Laden und Abrechnung betrifft das nicht.

Zusätzliche Anzeigen: **Externer Zähler** (nicht verbunden, verbunden,
Fehler; aktiv), **Begrenzt durch** (die gemeldete Begrenzungsquelle; aktiv;
eine Telemetrie ohne das Feld zeigt „Nichts“, ein leerer oder unbekannter
Text bleibt unbekannt), **Energiemanager** (aktiv; fehlt `emStatus` im
Telemetrie-Objekt, wird stattdessen der Einzelwert `telemetry/emStatus`
gelesen, ab Software 4.0.0, und eine Wallbox, die ihn nicht beantwortet,
wird nicht erneut gefragt), **Netzdienliches Laden eingerichtet** und
**aktiv**, **Relais vorhanden** und **Authentifizierung erforderlich**
(aktiv, aus den ohnehin gelesenen Objekten) sowie standardmäßig deaktiviert
**Boost aktiv**, **Netzdienlicher Eingang aktiv**, **Höchststrom externer
Zähler**, **Währungssymbol**, **RFID-Sperre aktiv** (die Anzeige von
`conf/rfid/secure`), **Marke** (`info/brand`) und **Marke des Gateways**
(`/gateway/brand`, gelesen wie die Verbindungszustände unten). Alle sind
Diagnose-Entitäten; unbekannte Codes bleiben unbekannt.

**Solarüberschuss** (standardmäßig deaktiviert) wird aus dem Ladezustand
abgeleitet: *verfügbar*, solange ein Fahrzeug vorbereitet, lädt, begrenzt
ist oder vom Fahrzeug pausiert wurde; *nicht verfügbar* beim Initialisieren,
bereit ohne Fahrzeug, bei Störung, nach Authentifizierung, beim
Phasenwechsel oder von der Ladestation pausiert; unbekannt ohne Zustand und
solange die Wallbox gesperrt ist. Dafür ist keine eigene Anfrage nötig.

**Weitere Felder der Objekte** werden zu deaktivierten Diagnose-Entitäten,
sobald die Wallbox sie sendet, und wie gemeldet angezeigt (kurzer Text, Zahl
oder an/aus; ihre Bedeutung ist nicht dokumentiert): aus der Telemetrie
**Gemeldete Temperatur**, **Ladefreigabe**, **Phasen** und **Zählerquelle**;
aus der Konfiguration **Licht**; aus der Geräteinformation **Angeschlossene
Phasen** (0 bis 3), **MID-Zähler vorhanden**, **Ablaufdatum MID-Zähler**,
**RFID-Leser vorhanden**, **Powerline (PLC) vorhanden**, **Seriennummer**,
Teilenummer, Seriennummer und Herstelldatum der beiden Platinen (**HCB-…**,
**HMI-…**) sowie Produkt, Hersteller und Softwareversion des externen
Zählers (**Externer Zähler – …**). Die Seriennummern sind nur Entitäten und
gelangen nie in die Diagnose; die Seriennummern des MID-Zählers und des
externen Zählers werden gar nicht gelesen.

**WLAN-Status** und **LAN-Status** (deaktivierte Diagnose-Sensoren) zeigen
den Verbindungsstatus, den das Gateway der Wallbox meldet
(`/gateway/wifi/state`, `/gateway/eth0/state`), als Text. Nur diese beiden
Pfade werden gelesen; Netzwerknamen, MAC-Adressen und Kennungen des Gateways
werden nicht gelesen. Jeder Pfad wird nach der Einrichtung einmal abgefragt;
ein Pfad ohne Antwort legt keinen Sensor an. Solange ein Sensor aktiviert ist,
wird sein Status im Informationsintervall (15 oder 30 Minuten) erneut gelesen.
Erwartet, an keiner echten Wallbox getestet; welche Werte eine Wallbox dort
meldet, ist noch nicht bekannt.

**Netzdienliches Laden eingerichtet** und **Relais vorhanden** werden als
Einzelwerte gelesen (`info/paragraph14a`, `info/relaisAvailable`, ab
Software 5.1.0) und erscheinen damit auch bei einer Wallbox, deren
Info-Objekt sie nicht meldet; die Felder des Info-Objekts bleiben der
Rückfall. An/aus, true/false und ein Wahrheitswert werden angenommen, alles
andere bleibt unbekannt (erwartet, an keiner echten Wallbox getestet).

**Regeln für jede Änderung:**

- Nichts wird gesendet, solange die Cloud pausiert, begrenzt oder nicht
  erreichbar ist oder eine Anmeldung fehlt.
- Unmittelbar vor dem Senden liest die Integration die Wallbox neu
  (`telemetry`, `conf`, `info` und den Wert selbst). Erlaubt der Zustand die
  Änderung nicht mehr, wird nichts gesendet.
- Eine Einstellung wird nur geschrieben, wenn die Wallbox sie als `writeable`
  meldet, nicht bei `available: false` und nicht bei `used: false`.
- Genau eine Anfrage je Aktion, nie wiederholt, auch nicht nach einer
  Zeitüberschreitung. Danach liest die Integration alle zwei Sekunden bis zu
  zwanzig Sekunden lang. Zeigt sich der neue Zustand nicht, wird die Aktion als
  nicht bestätigt gemeldet; die Wallbox kann sie trotzdem noch übernehmen.
- Zwischen zwei Befehlen liegen mindestens fünf Sekunden. Während die Wallbox
  gelesen wird, läuft keine Änderung.
- Starten wird nur angeboten, solange das Fahrzeug angesteckt ist und wartet
  (`Preparing`, vom Fahrzeug pausiert oder von der Ladestation pausiert bei
  einer Begrenzungsquelle, die ein Start beenden darf); Pausieren nur während
  des Ladens.
- Eine folgende Wallbox im Lastmanagement-Verbund nimmt keinen Befehl an, eine
  führende nur Start, Pause und Ladestrom. Steuert ein Energiemanager die
  Wallbox, werden Ladestrom, Boost, Ladebetriebsart sowie Solar-, Überlast- und
  Preiseinstellungen abgelehnt.
- Der Ladestrom lässt sich nur in der normalen Betriebsart ändern, nicht
  während eines Boosts und nicht, solange das Lastmanagement eines Verbunds die
  Wallbox begrenzt.
- Der Wechsel von Solar zurück in die normale Betriebsart beendet bei
  laufendem Boost zuerst den Boost (`cmd/force/limitReset`, durch Nachlesen
  bestätigt) und setzt fünf Sekunden später die Ladestrategie `default`.
  Schlägt dieser zweite Schritt fehl, sagt eine Meldung, dass der Boost
  beendet ist, die Wallbox aber weiter mit Solar lädt; nichts wird
  rückgängig gemacht. Ein Befehl weniger als fünf Sekunden zuvor lehnt die
  Änderung ab, ohne etwas zu senden. Ist die Strategie schon normal, wird
  nichts gesendet.
- Nichts geschieht zusätzlich von selbst: Nach einem Start wird keine
  Stromgrenze gesetzt (unter 6 A wird der Start mit einem Hinweis abgelehnt),
  und eine Leistungsgrenze unter 5 000 W wird nicht selbsttätig angehoben.
- Zugangsschutz: **Authentifizierung verlangen** und **RFID-Sperre** sind
  standardmäßig deaktiviert und ändern nur diese beiden Einstellungen, jede
  durch Nachlesen bestätigt. Ausgeschaltet kann jeder an der Wallbox laden;
  vor dem Einschalten der **RFID-Sperre** in der App prüfen, welche Karten
  eingelernt sind. Karten, ihre Namen und das Einlernen einer Karte bleiben
  in der App und gehören nicht zur Integration. Ladeprotokoll und
  Energieverlauf werden nur gelesen, wenn **Ladeverlauf lesen** eingeschaltet
  wird (siehe unten); auch dann werden keine Karten-, Nutzer- oder
  Authentifizierungsnamen gelesen.

**Warnhinweis Boost:** Boost lädt mit der vollen Hardware-Stromgrenze (bis
etwa 11 kW oder mehr). Ohne Überlastschutz kann das die Reserve des
Hausanschlusses übersteigen. Den Boost-Schalter bitte nur aktivieren, wenn
die Installation dafür ausgelegt ist.

**Software älter als 4.0.0:** Dort ist Boost eine eigene Ladebetriebsart. Eine
solche Wallbox bekommt die Auswahl **Ladebetriebsart** (standardmäßig
aktiviert) mit Manuell, Boost und, bei verbundenem externem
Zähler und schreibbarer `conf/chargingStrategy`, Solar; solange die Wallbox mit
Solar lädt, bleibt Solar in der Liste und wird angezeigt, ein Wechsel von dort
braucht aber ebenfalls die schreibbare Strategie. Boost-Schalter und die oben
beschriebene Auswahl entfallen. Angezeigt wird Boost, solange
`telemetry/forceActive` an ist, sonst Solar bei verbundenem Zähler und der
Strategie `solar-eco`, sonst Manuell. Ein Wechsel sendet diese Anfragen,
nacheinander, jede vor der nächsten durch Nachlesen bestätigt und mindestens
fünf Sekunden auseinander:

| Wechsel | Anfragen |
| --- | --- |
| Manuell → Boost | `info` neu lesen, `cmd/force/limit` mit der Hardware-Stromgrenze |
| Boost → Manuell | `cmd/force/limitReset`, danach `cmd/limit` mit dem Strom, den die Telemetrie meldet |
| Manuell → Solar | `conf/chargingStrategy` = `solar-eco` |
| Solar → Manuell | `conf/chargingStrategy` = `default`, danach `cmd/limit` wie oben |
| Boost → Solar | `cmd/force/limitReset`, danach `conf/chargingStrategy` = `solar-eco` |
| Solar → Boost | `conf/chargingStrategy` = `default`, danach `cmd/force/limit` wie oben |

Ohne verwendbare Hardware-Stromgrenze wird Boost abgelehnt, bevor etwas
gesendet wird. Meldet die Telemetrie keinen ganzen Strom von 6 bis 63 A,
entfällt das letzte `cmd/limit`, und eine Meldung weist darauf hin. Schlägt
ein späterer Schritt fehl, sagt die Meldung, dass der erste Schritt bestätigt
ist und die Wallbox jetzt manuell lädt; nichts wird selbsttätig rückgängig
gemacht. Steuert ein Energiemanager die Wallbox, lässt sich die Betriebsart
nicht ändern. Der Boost-Warnhinweis oben gilt auch hier. Erwartet, an keiner
echten Wallbox getestet.

**Authentifizierung:** Eine Wallbox, die eine Authentifizierung verlangt
(`conf.auth` an), startet erst nach einem `authenticate`-Befehl. Die
Integration sendet ihn nur, wenn das unter **Konfigurieren → Wallbox**
erlaubt ist (standardmäßig aus). Ab Software 5.1.0 sendet ein Start dann
`authenticate` und fünf Sekunden später `start`; bei älterer Software
sendet er nur `start`. Nach einem `authenticate` bestätigt nur „Charging“
oder „Limited“ den Start („Authenticated“ allein kann von der
Authentifizierung kommen). Ohne bekannte Softwareversion wird nichts
gesendet. Wird die
Authentifizierung abgelehnt oder bleibt sie unklar, wird kein Start
gesendet. Der optionale Authentifizierungsname ist der Name, den die
Hersteller-App verwendet; er bleibt in den Optionen des Eintrags und
erscheint nie in der Diagnose.

**Einstellungen je Wallbox:** Authentifizierung vor einem Start,
Authentifizierungsname und **Ladeverlauf lesen** gelten immer nur für eine
Wallbox. Mit mehr als einer Wallbox fragt **Konfigurieren → Wallbox** zuerst
nach der Wallbox und zeigt dann dasselbe Formular für sie; mit nur einer
Wallbox öffnet sich das Formular direkt. In beiden Fällen speichert es die
Einstellungen dieser Wallbox, in den Optionen des Eintrags unter einem
undurchsichtigen Schlüssel (nie die Wallbox-ID). Eine später hinzugefügte
Wallbox startet mit den Standardwerten (alles aus), nicht mit den Einstellungen
einer anderen Wallbox. **Update von 0.9.3 oder älter:** Die bisher
gespeicherten Einstellungen gehen beim ersten Start einmalig an jede Wallbox,
die der Eintrag schon hatte; eine bei diesem Start neue Wallbox erhält die
Standardwerte. Nach einem Wechsel zurück auf 0.9.3 stelle die
Wallbox-Einstellungen dort erneut ein (0.9.3 liest sie nur aus dem Eintrag);
das nächste Update übernimmt diese, und sie haben Vorrang vor den beim ersten
Update übernommenen Einstellungen. Wie der Authentifizierungsname erscheinen
diese Einstellungen nie in der Diagnose. Nur mit simulierten Wallboxen
getestet.

**Ablehnungen:** Lehnt die Wallbox einen Befehl oder eine Einstellung mit einem
Client-Fehler (HTTP 4xx) ab, erscheint die Meldung, dass die Änderung abgelehnt
und nichts geändert wurde; nichts wird nachgelesen oder erneut gesendet.

**Einzelwerte und Anfragen:** Nach der Einrichtung fragt die Integration jeden
Einzelwert einmal ab (höchstens vier je Abfragezyklus), um zu erfahren, ob es
ihn gibt und ob er schreibbar ist. Ein mit 403, 404 oder 406 beantworteter Wert
wird erst wieder abgefragt, wenn die Wallbox neue Software meldet oder die
Integration neu startet. Andere Ablehnungen (etwa 428
nach einer neuen Kopplung oder 423 nach einem geänderten Gerätepasswort, die
das ganze Gateway betreffen) und unbrauchbare Antworten werden im nächsten
Konfigurationsintervall erneut abgefragt; ein schon bekannter Wert behält so
lange seine Steuerung. Für die beiden Verbindungszustände gilt dasselbe im
Informationsintervall. Danach werden nur Werte erneut gelesen, die eine
aktivierte Entität anzeigt, im Konfigurationsintervall (5 oder 10 Minuten). Mit
den Standard-Entitäten sind das der Zustand des externen Zählers und, wo sie
antworten, die beiden Einzelwerte zu netzdienlichem Laden und Relais.

Die Diagnose nennt die Einzelwerte mit ihrem Pfad (bekannt, schreibbar,
abgelehnt, erneut versucht, abgefragt), ob die Firmware bekannt ist, und Zähler
der Schreibergebnisse, nie Werte, Namen, Etiketten, Marken oder Preise.

Außerdem nennt sie die Namen, nie die Werte, der Felder in den drei Objekten,
die die Integration nicht liest (`unknown_field_names` je Objekt, nur einfache
Tokens, höchstens 64 je Objekt), damit sich eine Antwort einer Wallbox mit dem
Gelesenen vergleichen lässt.

### Ladeverlauf (optional)

Unter **Konfigurieren → Wallbox** gibt es die Option **Ladeverlauf lesen**
(standardmäßig aus). Aus: Es wird nichts angefragt und keine Entität angelegt.
Ein: Die Integration liest etwa alle 30 Minuten (im Cloud-schonenden Profil alle
60 Minuten) das Ladeprotokoll der letzten 35 Tage und den Energieverlauf des
laufenden Monats: zwei Anfragen je Wallbox und Zeitraum, jede einmal gesendet
und nicht wiederholt. Eine Antwort mit 403, 404 oder 406 wird erst wieder
abgefragt, wenn die Wallbox neue Software meldet oder die Integration neu
startet (der Energieverlauf wird ab Software 5.0.0 erwartet). Sechs Sensoren
(und der deaktivierte Sensor **Kosten der letzten Ladung**) entstehen, sobald
die erste Antwort vorliegt:

| Sensor | Bedeutung |
| --- | --- |
| Beginn der letzten Ladung, Ende der letzten Ladung | `begin` und `end` der neuesten beendeten Ladung im Ladeprotokoll; eine Zeit ohne Versatz gilt als Ortszeit von Home Assistant, eine Ladung mit Ende in der Zukunft (falsche Uhr der Wallbox) wird ignoriert |
| Ladezeit der letzten Ladung | `chargingDuration` dieser Ladung in Sekunden, angezeigt in Minuten |
| Energie der letzten Ladung | `energy` dieser Ladung in kWh (an einer Power Charge 7000i S bestätigt); nennt der Eintrag seine Einheit, wird sie von Wh oder kWh umgerechnet, jede andere Einheit lässt den Wert unbekannt |
| Diesen Monat aus dem Netz geladen, Diesen Monat mit Solarenergie geladen | Summe der Werte von `gridEnergy` und `solarEnergy` vom Monatsersten bis jetzt in kWh (Einheit Wh oder kWh wird angenommen, sonst bleibt der Wert unbekannt) |

Aus den Antworten werden nur diese Felder gelesen. Authentifizierungsnamen,
Karten- und Nutzerdaten, Zähler-Seriennummern und Ladekennungen werden weder
gelesen noch gespeichert, protokolliert oder in die Diagnose übernommen. Die
Diagnose zeigt, ob jeder Teil aktuell ist, seine Fehlerkategorie, Anfragezähler
und die Namen, nie die Werte, der übrigen Felder eines Eintrags im
Ladeprotokoll (`chargelog_field_names`, nur einfache Tokens, höchstens 64). Die
Kosten einer Ladung werden aus `cost.total` gelesen, ihre Währung aus
`cost.currency`: Der deaktivierte Sensor **Kosten der letzten Ladung** zeigt
die Kosten der neuesten Ladung in dieser Währung (das eingestellte
Währungssymbol, wenn eine Ladung keine nennt). Wird die Option
ausgeschaltet, werden die Werte sofort vergessen; die Sensoren bleiben dann
nicht verfügbar. Ein Nutzer hat Pfade und Bedeutung der Felder an einer Power
Charge 7000i S bestätigt (Diskussion #111): Beide Teile waren
aktuell und ohne Fehler; die Energie der letzten Ladung (15,78 kWh) entspricht
dem Anstieg des Gesamtzählers der Wallbox in dieser Ladung, ihr Ende passt zu
Beginn plus Ladezeit, also stimmen Einheit (kWh) und Zeitzone der Zeiten; die
Monatssumme aus dem Netz (221,69 kWh) entspricht dem Anstieg des Gesamtzählers
seit dem Monatsersten. Die Solar-Monatssumme zeigte 0,0, plausibel ohne
externen Zähler und nicht weiter geprüft. **Erwartet, noch nicht bestätigt**:
Datumsformat der Abfrage bei anderen Softwareständen und Aufsummierung der
Solarwerte. Eine Antwort über 2 MiB wird abgewiesen und erscheint in der
Diagnose als ungültige Antwort.

### Aktion Ladeliste (optional)

Mit eingeschaltetem **Ladeverlauf lesen** antwortet die Aktion **Ladeliste der
Wallbox abrufen** (`bosch_buderus_heating.get_wallbox_charge_log`, **Gerät**:
das Gerät der Wallbox) mit den Ladungen eines gewählten Zeitraums: `start` und
`end` als Datum (Ortszeit von Home Assistant), höchstens sechs Monate; ohne
Angabe die letzten 30 Tage bis heute. Jeder Aufruf sendet genau eine Anfrage
(`cp0/chargelog`), ohne Wiederholung. Ein längerer Zeitraum, ein Ende vor dem
Beginn, ein Zeitraum, der über den ersten oder letzten Tag des Kalenders
hinausreichen würde (Jahr 1, 31. Dezember 9999), oder eine ausgeschaltete
Option werden ohne Anfrage abgelehnt. Jede Ladung enthält `start`, `end`,
`duration_seconds`, `energy_kwh`, `average_power_kw` (berechnet: Energie /
(Ladezeit / 3600); leer ohne Ladezeit), `cost` und `currency` (leer, wenn
die Ladung keine meldet; `currency` der Antwort ist die der neuesten Ladung,
sonst die eingestellte), älteste zuerst, höchstens 2.000
(`truncated` zeigt, wenn die Antwort mehr hatte). Karten-, Nutzer- und
Authentifizierungsdaten, Ladekennungen und Zähler-Seriennummern sind nie
enthalten. Erwartet, an keiner echten Wallbox getestet.

```yaml
action: bosch_buderus_heating.get_wallbox_charge_log
data:
  device_id: <Geräte-ID der Wallbox>
  start: "2026-10-01"
  end: "2026-10-31"
response_variable: charge_log
```
