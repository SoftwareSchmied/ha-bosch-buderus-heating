<!-- site:en -->

# Additional cloud air conditioners

I added support in v0.8.2-beta.6 for the Bacon **Midea Climate Series**.
Each selected, identified device receives one native Home Assistant `climate`
entity through the existing [account connection](bacon-connection.md).
This is separate from PointT heating-circuit cooling and the
[Midea/RWH water heaters](bacon-water-heaters.md). Air conditioners that
appear as their own gateway in the PointT gateway list (device type `rac`)
use a different backend, described in
[air conditioners on a PointT gateway](pointt-air-conditioners.md).

## Identification and supported functions

The case-sensitive prefixes of `appliance.type` are `Climate Series`,
`ac_186i3`, `ac_midea_unknown`, `ae_700`, `ae_midea_unknown`, `cl_7000i`,
`cl_7100i`, `cl_midea_unknown`, `ui_midea_unknown`, `rac_midea_unknown_v2`
and `climate_series`. These are family identifiers, not a list of physically
tested retail models. Device titles do not establish compatibility. Sharp
and other families need their own proven connection and contract.

| Function | Reported field | Command or interpretation |
| --- | --- | --- |
| Current temperature | Sensor `roomTemperature` | Floating-point reading, explicit unit; no scaling factor |
| Target temperature | State `tempSetpoint` | Integer Celsius value; offered minimum, maximum and step |
| On/off | State `powerEnabled` | Write this boolean only; retain the stored mode |
| Mode | State `opMode` | `auto`, `heat`, `cool`, `dry`, `fan`; the last maps to HA `fan_only` |
| Fan speed | State `fanSpeed` | `auto`, `quiet`, `low`, `medium`, `high`, `turbo` |
| Vertical swing | State `vSwingEnabled` | Independent boolean; HA swing `on` or `off` |
| Horizontal swing | State `hSwingEnabled` | Independent boolean; HA horizontal swing `on` or `off` |
| Eco | State `ecoEnabled` | Independent boolean; HA preset `eco` or `none` on the climate entity |

Only known options present in this device's metadata become writable choices.
Optional functions require their own field declaration, valid current value
and explicit `ro=false`. Missing `ro` means read-only. Capabilities update
without restarting; disappearing capabilities do not create replacement IDs.
The thermostat target control is offered in auto, heat and cool, including
when one of those modes is stored while power is off. As a local control
policy, it is omitted for fan-only and dry. To switch from either of those
modes and set a temperature, change the mode first.

Power and operating mode are separate device commands. Selecting a non-off
HA mode deliberately combines `powerEnabled=true` with the requested
`opMode`. Turning on alone retains a known, offered stored mode. Selecting
off changes only power. A combined HA target/mode request validates every
field before sending one patch. This composition is tested synthetically;
its physical effect still needs device confirmation.

The chosen mode does not prove compressor activity. I do not publish
`hvac_action`, a fabricated idle state, heating activity or cooling activity.
Eco appears as the HA preset `eco` (with `none` for normal operation) only
when the device declares `ecoEnabled` with `ro=false` and reports a boolean.
A preset change sends only `ecoEnabled` and needs the usual reported
confirmation. The other comfort functions are switches (below); schedules are
not offered; timers, lifetime energy totals and daily statistics are described
below. The fan speed named `turbo` is distinct from the comfort function
*Turbo* (`fullPowerEnabled`) and is never changed by the Eco preset.

## Comfort functions (expected, untested on a real unit)

Since 0.9.3-beta.7 each comfort function the unit reports as a boolean
`*Enabled` field of its state becomes a switch once the unit declares it
writable (`ro=false`). Since 0.9.3-beta.8 the known functions in the table
below are enabled by default; another field stays disabled by default. Power and both swing directions stay
part of the climate entity. Known functions carry the names of the app:

| Field | Switch |
| --- | --- |
| `fullPowerEnabled` | Turbo |
| `ionizerEnabled` | Advanced ionizer |
| `sleepEnabled` | Sleep |
| `setbackEnabled` | 8° heating |
| `ecoEnabled` | Eco (the same field as the Eco preset of the climate entity) |
| `savePlusEnabled` | Save + |
| `breezeAwayEnabled` | Wind avoid me |
| `displayEnabled` | Display (configuration) |
| `childLockEnabled` | Child lock (configuration) |

Another `*Enabled` field gets a neutral name from the field name, for example
*Foo bar* for `fooBarEnabled`. While the unit is switched off, and for about
5 to 60 seconds after switching it on, it declares these fields read-only.
The switch then keeps showing the reported state with the attribute
`writable: false`, and a change is refused with a message instead of being
sent. Some units leave the fields out while off: the switch then stays
registered and is unavailable until the unit reports the field again, also
after a restart of Home Assistant. Functions that exclude each other (for
example Turbo, Eco and Sleep) are left to the unit: a change counts only when
the unit reports it, and a change the unit does not take is reported as not
confirmed and never sent again. Every change reads the state fresh, sends only
that field and waits for the reported value, like the other controls. I tested
this with simulated messages only.

## Timers and energy totals (expected, untested on a real unit)

I added these in 0.9.2-beta.3 from documented and observed device behavior. I
have not run them against a real unit.

**Timers.** Two number entities, *Switch-on timer* and *Switch-off timer*
(minutes, 0 stops the timer), both enabled by default since 0.9.3-beta.8. The unit stores each
timer as an absolute time (`onTimestamp`, `offTimestamp`, whole seconds since
the epoch, 0 for none); the entity shows the minutes that remain (rounded up,
at most 1440) and sends one minute-aligned absolute time. A timer is offered
only when the device declares the field writable (`ro=false`), reports a
valid value and declares no step other than 60 seconds. Without that there is
no entity. The integration refuses a time in the past, more than
one day ahead, and a switch-on and a switch-off time in the same minute. A
time less than 10 seconds ahead moves to the next minute, so that it cannot
be in the past when it reaches the unit. A
timer can switch the unit on or off later without anyone present. Every write
reads the state fresh, sends exactly one command, waits for the reported value
and never repeats. Schedules (`racSchedule`) are not offered; Home Assistant
automations can replace them.

**Energy totals.** Six sensors in kWh per unit, all disabled by default: total
electrical energy for heating, cooling, dehumidifying and fan only, and total
thermal output for heating and cooling. They come from one read-only query to
the history service of the same cloud (`history` host, `/graphql`). Since
0.9.3-beta.7 they have the state class `total` and can be chosen in the
Energy dashboard. Not `total_increasing`: that a total never falls is not
established, so a lower value counts as a correction instead of a new start.
For the Energy dashboard use either these totals or the daily statistics
below for a mode, never both, or the same energy counts twice. The daily
statistics reach back further; the totals follow within 30 minutes.
Request budget: at most one query per unit every 30 minutes, none while no
energy entity of that unit is enabled and none while the unit is offline. The
query uses the same sign-in token and request limit as every other request of
the account, and the pause after a rate limit (429) of this cloud (since
0.9.3-beta.8 apart from the heating cloud's pause). If the service answers 404,
405, 403 or a second 401, I stop the query for the rest of the session and log
it once; the sensors stay unavailable. After other failures the query waits 5
minutes, then longer each time, at most 30 minutes. Values older than two hours become
unavailable. Water heaters and air purifiers get no energy sensors; water
heaters get [daily statistics](bacon-water-heaters.md#daily-statistics-expected-untested-on-a-real-device).

## Live values (expected, untested on a real unit)

Since 0.9.3-beta.7 three sensors per unit, all disabled by default, show the
newest extended record the unit sent to the history service: *Electrical
power* (W), *Outdoor temperature* (°C) and *Compressor frequency* (Hz), each
with the attribute `measured_at` (the time of the record). The units are
taken as named; that is expected, not confirmed on a real unit. One query
every five minutes reads the records of the last two hours, only while one of
these sensors is enabled and the unit is online, with the same token and
request slot as the other requests of the account and the pause of this cloud. A record older than two
hours is not shown as current: the sensors are then unavailable. A value
outside a plausible range (power 0 to 20,000 W, outdoor temperature -50 to
70 °C, frequency 0 to 300 Hz) is left out, never shown as 0. If the service
answers 404, 405, 403, a second 401 or does not know the query (a schema
error, for example a validation error), the live values stop for the rest of
the session and this is logged once; other failures, since 0.9.3-beta.8 also
any other error answer, wait 5 minutes, then longer. These values are not energy and are not meant for
the Energy dashboard.

## Daily and monthly statistics (expected, untested on a real unit)

The electricity use per day is imported from the history service of the
account's region as long-term statistics of Home Assistant, one per mode: heating, cooling, dehumidifying and fan only. They are
no entities: they appear in statistics graphs (day, week, month) and can be
added to the Energy dashboard (unit kWh, with a sum). The name is the device
name followed by the kind, for example *Appliance (…) Electricity heating (kWh expected)*.

- One row per completed day at local midnight, the day's value as state and
  the running total as sum. Today is never written.
- The first import reaches back 400 days, from the first day of that month.
  Older months come once as one row each on their first day, before the days,
  in the same statistic; a month never has both.
- A statistic starts with its first value above zero, so modes that are never
  used get none.
- The last 31 days are read again in each cycle; a day that changed later in
  the cloud is replaced and the following sums follow.
- A value that is missing, negative, not a number or above 1,000 kWh per day
  (31,000 per month) is left out, never taken as 0, and counted in the
  diagnostics.
- Load: the first cycle 15 minutes after the start, then every 3 hours, at most
  8 requests per device and cycle (months included); a first import is spread
  over several cycles. Since 0.9.3-beta.8 a month query with more pages than
  that goes on in the next cycle with the token of its next page (kept over a
  restart); if the service no longer takes that token, the query starts once
  from its first page again, after the months already read. Requests share the
  sign-in token and the request slot with the other requests of the account,
  and the pause after a rate limit with the other requests of this cloud.
- If the service answers 403, 404, 405, a second 401 or a schema error to the
  query (for example a validation error), the import of that device stops
  until the next start and is logged once; other devices go on. Other
  failures, since 0.9.3-beta.8 also any other error answer, wait an hour.
- The import runs while the device is selected and assigned to the account,
  also while it is offline (the values are kept in the cloud). Where it stands
  is stored privately and removed with the entry; an empty state continues
  from the rows already recorded, so no sum runs backwards.
- The service groups days with the time zone offset of the moment of the
  request; around a change of summer time a day may be grouped an hour off.
  After a change of the Home Assistant time zone
  the days already written stay as they are.

The amounts are taken as kWh; this is expected and not confirmed on a real
device.

## Units, validity and command confirmation

Metadata is read from `shadows.state` and `topics.sensor` in `topics/meta`.
Celsius aliases are `C`, `degC`, `Celsius`, `ºC` and the standard `°C`
notation, also in another letter case (`celsius`). Sensor units `degF`, `°F`,
`ºF` and `Fahrenheit` (also in another letter case) are converted to Celsius
internally; a bare `F` stays unknown.
The target command contract uses integer Celsius degrees. A Fahrenheit target
metadata declaration is not enabled without a separately verified contract.
Home Assistant may display and accept Fahrenheit; absolute temperatures and
the target step are converted separately using current HA conversion APIs.

Targets require integer limits and step. The integer metadata default is
step 1 when omitted. The minimum anchors the grid; the upper endpoint is
restricted to that grid. Values outside the grid are rejected, never rounded.
Only negligible floating-point conversion noise is tolerated. Since
0.9.3-beta.8 a target set while Home Assistant shows Fahrenheit is the
exception: Home Assistant converts it into Celsius (72 °F is 22.22 °C), and the
nearest step counted from the minimum is written (22 °C), as for the water
heaters. A target set in Celsius is written as set. The local
target guard is 0..50 °C and the room-reading guard is -50..70 °C. These are
implementation plausibility checks, not manufacturer specifications.
Null, malformed, missing and incompatible values stay unknown.

Every command reads fresh state under the device lock, rechecks the exact
model, metadata, rights, limits, options and connectivity, and sends only
the requested fields. It never sends a stale copy of the complete state.
Unrelated app changes, custom names, timers and advanced flags are preserved.
Pending desired changes block another write. Only a newer matching reported
state confirms success; a desired-state acknowledgement is insufficient.
Unconfirmed writes make the entity unavailable until a regular read resolves
the uncertainty. Disconnects, rejections and timeouts never trigger replay.
The protocol has no verified compare-and-swap token: convergence is confirmed,
but simultaneous external writes to the same field cannot be attributed
exclusively to this client.

Availability and freshness follow the connection foundation: the newest
information message sets online status, which is enough for availability
(see [the connection foundation](bacon-connection.md)).
Reported state fields age after 15 minutes and sensor fields after one hour;
the integration's own state read every five minutes keeps the state current.
A unit that sends no measurement for more than an hour shows its room
temperature as unknown but stays available while its state is current. After a
reconnect of the integration, earlier readings stay visible within those limits; after a
membership loss or a re-added device all needed streams must arrive again.
Old, duplicate or retained sensor messages do not refresh readings. A changed
model clears cached capabilities and values. The same HA entity identity is
retained across reconnects and reloads.

Schema 23 adds aggregate `air_conditioners.midea_climate` counts for identified
devices and current metadata/sensor streams. It includes no temperatures,
settings, model strings, device IDs or raw messages, and makes no extra
requests. These are data-reception counts, not HA registry counts.

## Validation and open device checks

I tested two synthetic profiles labelled `ac_186i3` and `cl_7000i` with different
offered modes, fan options, target grids and swing capabilities. Their
differences are deliberate test inputs, not claims about those retail models.
Tests cover malformed metadata, changing rights and limits, mixed units,
simultaneous changes, missing/duplicate/delayed confirmations, independent
freshness, reconnects and stable registration. Real HA service tests exercise
German/Celsius and English/Fahrenheit, both translation catalogs and entity
or device targeting. Real aiomqtt encoding is tested with both profiles
against a local WebSocket broker. The full suite also checks existing PointT
and water-heater behavior.

The account checked during P08 contained no Bacon devices. I have not installed
this package on a real climate unit or changed physical device settings.
Each actual model still needs confirmation of identification, metadata,
message frequency, readings, mode/target behavior and physical write effects.
The implementation is included in Beta.6; these software tests do not establish
physical-device compatibility.

<!-- site:de -->

## Deutsch

Ich habe die Midea Climate Series in v0.8.2-beta.6 als eigene Klimaentität ergänzt.
Sie zeigt die gemeldete Raumtemperatur, den Sollwert und die Betriebsart.
Ein/Aus, Betriebsarten, Lüfterstufen und beide Schwenkrichtungen richten sich
nach den Optionen und Schreibrechten des jeweiligen Geräts. Andere Familien
wie Sharp sind damit noch nicht abgedeckt. Die vorhandene Heizkreis-Kühlung
bleibt getrennt.

Die Betriebsart allein belegt keinen laufenden Kompressor. Deshalb gibt es
keine daraus abgeleitete Anzeige für tatsächliches Heizen oder Kühlen.
In Automatik, Heizen und Kühlen ist der gültige Sollwert einstellbar, auch
bei ausgeschaltetem Gerät mit einer dieser gespeicherten Betriebsarten.
Bei Lüften und Entfeuchten blende ich diesen Regler als eigene Bedienregel
aus. Für einen anschließenden Temperaturwechsel ist zuerst die Betriebsart
umzustellen. Meldet das Gerät `ecoEnabled` als beschreibbar und liefert einen
Ein/Aus-Wert, kannst du Eco über die Voreinstellung `eco` oder `none` der
Klimaentität schalten. Dabei sende ich nur dieses Feld; die Lüfterstufe Turbo
bleibt unverändert. Programme bietet die Integration nicht an; Timer,
Gesamtverbrauch und Tages- und Monatsstatistik stehen unten.

### Komfortfunktionen (erwartet, am echten Gerät ungetestet)

Seit 0.9.3-beta.7 wird jede Komfortfunktion, die das Gerät als Ein/Aus-Feld
`*Enabled` meldet, zu einem Schalter, sobald das Gerät sie als beschreibbar
(`ro=false`) meldet: Turbo, Ionisator, Schlafmodus, 8° Heizen, Eco
(dasselbe Feld wie die Voreinstellung der Klimaentität), Save +, Luftstrom
weg von mir, Display und Kindersicherung, seit 0.9.3-beta.8 standardmäßig
aktiviert; weitere Felder erhalten einen neutralen Namen aus dem Feldnamen
und bleiben standardmäßig deaktiviert. Ein/Aus und
die Schwenkrichtungen bleiben in der Klimaentität. Im ausgeschalteten Zustand
und etwa 5 bis 60 Sekunden nach dem Einschalten meldet das Gerät die Felder
als nicht beschreibbar: Der Schalter zeigt dann weiter den Zustand mit dem
Attribut `writable: false` und lehnt eine Änderung mit einer Meldung ab,
statt sie zu senden. Lässt ein Gerät die Felder im ausgeschalteten Zustand
weg, bleibt der Schalter bestehen und ist bis zur nächsten Meldung nicht
verfügbar, auch nach einem Neustart. Gegenseitige Ausschlüsse (etwa Turbo,
Eco, Schlafmodus) entscheidet das Gerät; eine Änderung gilt erst mit dem
gemeldeten Zustand und wird nie erneut gesendet. Getestet habe ich das nur
mit simulierten Nachrichten.

### Timer und Gesamtverbrauch (erwartet, am echten Gerät ungetestet)

Ich habe beides in 0.9.2-beta.3 nach dokumentiertem und beobachtetem
Geräteverhalten ergänzt. Gegen ein echtes Gerät habe ich es nicht laufen lassen.

**Timer.** Zwei Zahlen-Entitäten, *Einschalt-Timer* und *Ausschalt-Timer*
(Minuten, 0 stoppt den Timer), beide seit 0.9.3-beta.8 standardmäßig
aktiviert. Das Gerät
speichert jeden Timer als absolute Zeit (`onTimestamp`, `offTimestamp`, ganze
Sekunden seit der Epoche, 0 für keinen). Die Entität zeigt die verbleibenden
Minuten (aufgerundet, höchstens 1440) und sendet eine auf die Minute gerundete
absolute Zeit. Ein Timer wird nur angeboten, wenn das Gerät das Feld als
beschreibbar (`ro=false`) meldet, einen gültigen Wert liefert und keine andere
Schrittweite als 60 Sekunden angibt; sonst entsteht keine Entität. Ich
lehne eine Zeit in der Vergangenheit, mehr als einen Tag Vorlauf und gleiche
Minute für Ein- und Ausschalten ab. Eine Zeit mit weniger als 10 Sekunden
Vorlauf rutscht auf die nächste Minute, damit sie beim Gerät nicht schon
vergangen ist. Ein Timer kann das Gerät später ohne
Anwesenheit ein- oder ausschalten. Jeder Schreibvorgang liest den Zustand
frisch, sendet genau einen Befehl, wartet auf den gemeldeten Wert und
wiederholt nie. Zeitpläne (`racSchedule`) biete ich nicht an; Automationen in
Home Assistant können sie ersetzen.

**Gesamtverbrauch.** Sechs Sensoren in kWh je Gerät, alle standardmäßig
deaktiviert: elektrische Gesamtenergie für Heizen, Kühlen, Entfeuchten und
nur Lüfter sowie abgegebene Wärme gesamt für Heizen und Kühlen. Sie kommen aus
einer rein lesenden Abfrage beim Verlaufsdienst derselben Cloud (Host
`history`, `/graphql`). Seit 0.9.3-beta.7 haben sie die Zustandsklasse
`total` und lassen sich im Energie-Dashboard wählen (nicht
`total_increasing`, weil nicht belegt ist, dass ein Gesamtwert nie sinkt).
Je Betriebsart gehört entweder dieser Gesamtwert oder die Tagesstatistik
unten ins Energie-Dashboard, nie beides, sonst zählt dieselbe Energie doppelt.
Anfragebudget: höchstens eine Abfrage je Gerät alle 30 Minuten,
keine, solange keine Energie-Entität dieses Geräts aktiviert ist, und keine,
solange das Gerät offline ist. Die Abfrage nutzt dasselbe Anmelde-Token und die
Anfragebegrenzung wie alle anderen Anfragen des Kontos und die Pause nach einer
Ratenbegrenzung (429) dieser Cloud (seit 0.9.3-beta.8 getrennt von der Pause der
Heizungs-Cloud). Antwortet der Dienst mit 404, 405, 403
oder einem zweiten 401, beende ich die Abfrage für den Rest der Sitzung und
schreibe das einmal ins Protokoll; die Sensoren bleiben nicht verfügbar. Werte
älter als zwei Stunden werden nicht verfügbar. Warmwassergeräte und
Luftreiniger erhalten keine Energiesensoren; Warmwassergeräte erhalten eine
Tagesstatistik.

**Livewerte (erwartet, am echten Gerät ungetestet).** Seit 0.9.3-beta.7
zeigen drei standardmäßig deaktivierte Sensoren je Gerät den neuesten
erweiterten Datensatz des Verlaufsdienstes: *Elektrische Leistung* (W),
*Außentemperatur* (°C) und *Verdichterfrequenz* (Hz), jeweils mit dem Attribut
`measured_at` (Zeit des Datensatzes). Die Einheiten sind angenommen, nicht an
einem Gerät bestätigt. Eine Abfrage alle fünf Minuten liest die Datensätze der
letzten zwei Stunden, nur solange einer dieser Sensoren aktiviert und das
Gerät online ist. Ein Datensatz, der älter als zwei Stunden ist, gilt nicht
als aktuell; die Sensoren sind dann nicht verfügbar. Unplausible Werte bleiben
weg, nie 0. Kennt der Dienst die Abfrage nicht (404, 405, 403, zweites 401
oder ein Schemafehler zur Abfrage, etwa ein Validierungsfehler), enden die
Livewerte für die Sitzung (einmal im Protokoll); andere Fehler, seit
0.9.3-beta.8 auch jede andere Fehlerantwort, warten 5 Minuten, dann länger.

**Tages- und Monatsstatistik (erwartet, am echten Gerät ungetestet).** Den
Stromverbrauch je Tag übernehme ich vom Verlaufsdienst der Region des Kontos
als Langzeitstatistik von Home Assistant, je Betriebsart (Heizen, Kühlen,
Entfeuchten, nur Lüften) eine. Das sind keine Entitäten: Sie erscheinen in
Statistik-Diagrammen (Tag, Woche, Monat) und lassen sich im Energie-Dashboard
auswählen (kWh, mit Summe). Je abgeschlossenem Tag eine Zeile zu lokaler
Mitternacht, der Tageswert als Zustand und die laufende Summe; heute wird nie
geschrieben. Der erste Import reicht 400 Tage zurück, ab dem Ersten dieses
Monats; ältere Monate kommen einmal als je eine Zeile am Monatsersten vor den
Tagen in derselben Statistik, nie ein Monat doppelt. Eine Statistik beginnt
mit ihrem ersten Wert über null. Die letzten 31 Tage lese ich in jedem Durchlauf
erneut; ein später geänderter Tag wird ersetzt, die Summen danach folgen.
Fehlende, negative, ungültige oder über 1.000 kWh je Tag (31.000 je Monat)
liegende Werte bleiben weg, nie 0, und werden in der Diagnose gezählt. Last:
erster Durchlauf 15 Minuten nach dem Start, dann alle 3 Stunden, höchstens 8
Anfragen je Gerät und Durchlauf (Monate eingeschlossen), mit demselben Token und
Anfrageplatz wie die anderen Anfragen des Kontos und der Pause dieser Cloud. Seit
0.9.3-beta.8 setzt eine Monatsabfrage mit mehr Seiten im nächsten Durchlauf mit
dem Token ihrer nächsten Seite fort (auch über einen Neustart); nimmt der Dienst
dieses Token nicht mehr an, beginnt sie einmal neu ab der ersten Seite, nach den
schon gelesenen Monaten. Bei 403,
404, 405, einem zweiten 401 oder einem Schemafehler zur Abfrage (etwa einem
Validierungsfehler) endet der Import dieses Geräts bis zum nächsten Start
(einmal im Protokoll), andere Geräte laufen weiter; andere Fehler, seit
0.9.3-beta.8 auch jede andere Fehlerantwort, warten eine Stunde. Der Stand wird privat
gespeichert und mit dem Eintrag gelöscht; ein leerer Stand setzt an den schon
aufgezeichneten Zeilen fort. Der Dienst fasst Tage mit dem Zeitversatz zum
Zeitpunkt der Anfrage zusammen; um eine Zeitumstellung kann ein Tag um eine
Stunde verschoben sein. Die Mengen werden als kWh angenommen;
das ist erwartet, an keinem echten Gerät bestätigt.

Jeder Schreibzugriff prüft die aktuellen Fähigkeiten erneut und ändert nur
die angeforderten Felder. Die Rückmeldung muss den neuen Zustand bestätigen.
Bei unklarem Ausgang wird der Befehl nicht wiederholt. Die gleichzeitige
Änderung desselben Felds durch einen anderen Client lässt sich dem Protokoll
nach nicht eindeutig zuordnen.

Isttemperaturen dürfen mit belegter Celsius- oder Fahrenheit-Einheit kommen.
Für den Gerätesollwert sind derzeit ganze Celsiusgrade mit gültigen Grenzen
und Schrittweiten erforderlich. Home Assistant übernimmt eine gewünschte
Fahrenheit-Anzeige und Eingabe. Seit 0.9.3-beta.8 schreibe ich einen in
Fahrenheit gesetzten Sollwert, den Home Assistant in Celsius umrechnet (72 °F
sind 22,22 °C), als nächstgelegene Stufe ab dem Minimum (22 °C), wie bei den
Warmwassergeräten. Ein in Celsius gesetzter Sollwert wird unverändert
geschrieben. Ungültige Werte werden nicht gerundet oder durch Null ersetzt. Die genannten Schutzgrenzen sind keine Herstellerangaben.

Beide Testprofile sind ausdrücklich synthetisch. Ich habe die HA-Bedienung,
DE/EN-Texte, die MQTT-Nachrichten und die Wiederherstellung geprüft.
Die tatsächlichen Modellfähigkeiten und Schreibwirkungen müssen weiterhin
an einem Klimagerät bestätigt werden. Die Implementierung ist in Beta.6 enthalten;
die Softwaretests bestätigen noch keine Kompatibilität am realen Gerät.
