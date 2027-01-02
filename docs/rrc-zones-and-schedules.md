<!-- site:en -->

# RRC zones and heating schedules

I added separate RRC zone readings, controls and an editor for the heating and
hot water schedules. These functions require compatible resources from the
selected PointT gateway. They do not establish support for every device marketed
with an RRC controller. On a TC100.2, the zone readings, the mode, the manual
and the temporary setpoint, the program selection and advancing the next switch
point are confirmed (see [room
controllers](room-controllers.md#what-is-confirmed)); editing switch points and
other models still need confirmation on a real device.

## Discovery and readings

RRC uses `/zones/zn{id}`, independently of ConnectKey's `/zones/zone{id}`.
I obtain IDs from reported references or the `value` array of a validated
`zoneArray` at `/zones/list`. Only then do I probe `/programs` and
`/programs/list`. Program IDs come from references or the reported
`programArray`. I do not scan a range of guessed device or program IDs.
Rooms are created and deleted in the EasyControl or MyMode app or on the
controller (a room name can also be changed here, see
[room controllers](room-controllers.md#zones)); new rooms appear after the next discovery, for example after
a reload of the integration.

Known zone fields and the weekly resource of each reported program are
probed even if its directory returns 403, 404 or 406. Discovery retains
its limits of 30 paths per batch, 512 paths overall and eight levels.
Successfully discovered values recover through normal polling. Failed
optional probes do not become recurring requests. Day resources are read
when editing, rather than polling seven days in addition to each week.

| Zone suffix | Meaning | Control |
|---|---|---|
| `temperatureActual` | Measured room temperature | Reading |
| `temperatureHeatingSetpoint` | Current heating target | Reading |
| `manualTemperatureHeating` | Stored manual heating target | Number |
| `clockOverride/temperatureHeating` | Temporary heating target | Reading |
| `userMode` | Manual or scheduled operation | Select |
| `clockProgram` | Selected program ID | Select from the current program list; `0` detaches the zone from its schedule |

I preserve temperature precision. I accept the reviewed Celsius unit
spellings `C`, `°C` and `ºC`, without importing other families' conversion
rules. False or malformed `used`/`available` flags, invalid values, numeric
error markers and incompatible shapes do not produce a usable reading.
The measured room temperature (`temperatureActual`) and the
active target (`temperatureHeatingSetpoint`) are shown also with `used`
false and outside their reported `minValue`/`maxValue`; error markers,
`available` false and values outside -50 to 100 °C give none. A
`userMode` with `used` false is shown and offers no change, and a mode
that is not known keeps the zone's climate shown without a mode.
I also accept the exact strings `"true"` and `"false"`, which the
TC100.2 sends; other spellings and numbers remain malformed.
The measured temperature and active target are enabled by default; the
remaining reading mirrors are optional. Controls have separate stable IDs.

A zone name from `/zones/zn{id}/name` prefixes the zone's entity names. The
controller sends it in Base64: canonical Base64 that decodes to printable
UTF-8 text is shown decoded, any other text as it is, and an empty or
unprintable name falls back to "RRC zone {id}". Only the names change;
entity IDs and unique IDs stay. Program names and the names inside
`/zones/list` and `/programs/list` are not used.

Only offered, known `manual` and `clock` options can be written. If the
controller sends no `allowedValues` key for `userMode` at all, as the
TC100.2 does, I offer exactly `manual` and `clock`; another current mode
keeps the select unavailable. An empty or
different list keeps the strict rules. A mode reported with `used` true and
`available` false is locked by the controller, for example while the system
cools: the select keeps showing the current mode, and a change is refused
with its own message before anything is sent. This applies only to
`userMode`; other fields with `available` false stay unavailable.

The manual
target uses this resource's current bounds and advertised step. An absent
step uses a 0.5 °C UI increment; it does not prove an additional API rule.
Changing a manual target does not also change the operating mode.
Changing the selected program does not switch the zone into scheduled mode.
A zone can be detached from its heating schedule with the option 0 (no
schedule), like the app; a zone that already reports 0 shows this option
instead of an unknown state (expected, untested). The option is offered when
the controller reports the selection as writable with a `minValue` of 0, as a
TC100.2 and a CT200 do, or without any `minValue` (only an explicit
`minValue` above 0 leaves it out), or when the zone reads 0; it is sent as `0.0` and
read back. What the controller then does with the zone is not confirmed. A
zone that runs manually (`used` false) keeps showing its program.
On room controllers of the RRC 2.0 platform the zone climate also sets and
clears a temporary setpoint until the next switch point; see
[room controllers](room-controllers.md#zones) for these functions and what
is confirmed.

## Editing a weekly program

Open the integration's **Configure** action, then **Room controller schedules**.
Choose a program, weekday and existing point. The dialog accepts hours and
minutes, with no seconds field. Program IDs identify shared schedules;
changing a schedule affects all zones using it. Weekday names and field
labels follow the Home Assistant profile language, including when it differs
from the system language.

The reviewed format is `weekProgram` with a `value` array. Every point has
`d` (`Mo Tu We Th Fr Sa Su`), `t` (minutes since midnight) and `Th`
(Celsius), and may have `name`, a whole number. `week` supplies all
weekdays. A day program (`dayProgram`) may leave out `d`; its weekday is
then the one of its path. A day is written through the corresponding
lowercase English path, such as `/programs/pg3/monday`, with a body shaped
as `{"value":[{"d":"Mo","t":425,"Th":21.5}]}`: every point of that day with
`d`, `t` and `Th`, without `name`. This is a synthetic format example, not
a suggested setting.

The form with `name` and the day programs without `d` are the ones a
TC100.2 reported. Reading them is checked against those reports; writing
them is expected, untested. Before the change, and when the change is read
back, the integration compares only the day, time and temperature of each
point; a different `name` does not stop the change, and it is not sent.

The editor permits the reviewed five-minute time raster and 5 to 30 °C in 0.5
°C steps. It changes one existing point and preserves the other points of that
day. It also adds a point to a day (default 12:00 and 15 °C;
five minutes later while the time is taken) and deletes one. A day holds at
most six points: a fixed limit, not one the controller reports. Several
switch points of a room controller heating schedule can be deleted at once,
down to an empty day, like the app; what the controller does on a day without
switch points is not confirmed (expected, untested). The day is then sent as
`{"value": []}`, and an empty day or a week without any switch point can be
filled again. Each change shows the day before and after and then sends the whole
day once. A day of a room controller heating schedule can be copied to other
days; the whole week is sent once as `PUT /programs/pgN/week` (every point as
`{d, t, Th}`, sorted, without `name`) and read back, like the app (expected,
untested). The week is read fresh first, so a change made in the app to any
day stops the copy.

On a room controller with a heat pump, the schedule dialog points out when a
switch point differs from the week's first switch point by 2 K or more, as
large setbacks can cost efficiency. The comparison is always with
the first switch point of the week (Monday first), not with the one before;
the note also shows before a change is saved when only the change brings it.
It is only a note and changes nothing that is sent. A hybrid system, a boiler
or an unknown heat source gets no note.

Room controller heating schedules can be created, renamed, copied and
deleted, like the app; deleting asks for confirmation and does not change the
zones that use the schedule (expected, untested). The only schedule of a
controller can be deleted too, after a second confirmation that names the
zones then left without a schedule; a new schedule can be created from the
empty list afterwards. This is offered only while the program list reads
validly (an empty list included) and the controller reports the name of
every listed program as writable (`/programs/pgN/name`), because creating and
deleting have no flag of their own. A new schedule is created with
`POST /programs` and its name, renamed with `PUT /programs/pgN/name`, and
deleted with `DELETE /programs/pgN`; a copy creates a schedule and then
writes the week of the original once. Each request is sent once and read
back; a creation that stays open blocks the next one until the list shows it
or ten minutes have passed, and a copy whose week fails keeps the new
schedule without deleting or repeating anything: the dialog then ends on a
page that says so instead of offering to send the copy again. Names are sent as Base64 of
their UTF-8 text. Like the app, a name longer than 32 bytes is shortened,
never inside a character (an umlaut or an emoji with its joiners, skin tone
or flag stays whole or is left out), and the stored name is shown afterwards;
an empty or unprintable name is refused. A suggested name for a copy keeps
its number within the 32 bytes. At most 24 schedules are created,
the limit of the app. After a creation or deletion whose request went out the
system is searched again, so that a new schedule's week and name are read; a
change refused before sending searches nothing. If the cloud access pauses
just then, the search follows once the pause is over, and several changes
meanwhile lead to one search. A search that fails is tried again after 5
minutes, then 15 minutes, an hour and longer waits. Empty, unsorted,
duplicate or extended formats remain unchanged. A switch point whose time is
a whole number written with a decimal point (`360.0`) or lies outside the
day (shown clamped to 00:00 or 23:59), or whose temperature lies outside 5 to
30 °C, is shown as read; such a schedule stays read-only and is never
written, also not by copying a day. Supported readable formats can
be viewed; unknown fields, a point key other than `d`,
`t`, `Th` and `name`, or a `name` that is not a whole number prevent
editing and survive an unchanged parser/encoder round trip. An unsupported shape is not
presented as a valid schedule.

These are recurring local wall-clock times, without calendar dates or UTC
conversion. A stored Sunday 02:30 remains 02:30 regardless of the HA time
zone. The controller's execution during a clock change still needs device
confirmation. A day with no points is not labelled as heating off.
The holiday calendar and its existing dialog keep their own semantics.

The schedule view also shows the week as a read-only table (weekly view);
a day without points is marked as such.

### Hot water week program

The same dialog lists the hot water week program of the controller
(`/dhwCircuits/dhw1/programs/pg1/week`, points `{d, t, dhw}`) where it can
be changed, and edits it with the steps of the heating schedules: a draft
of the whole week, before and after, one PUT of the whole week as
`{"value": [...]}`, read back with the RRC schedule. The levels are program
levels (high, off, low, eco), not temperatures: new points get `high` or
`off`; `low` and `eco` stay where the program already uses them (their
meaning depends on the heat source). On a room controller with a heat pump
(not a hybrid system), new hot water switch points can also be set to Eco
and Eco+, like the app (expected, untested); the dialog then names the levels
Off, Eco (`low`), Eco+ (`eco`) and Comfort (`high`). With a hybrid system, a
boiler or an unknown heat source new points get only `high` or `off`. A
level as read is kept as read (`Off` stays `Off`). Six points per day (fixed
limit) and five-minute times. A hot water week the controller reports out
of order is sorted by day and time when it is read, so the current level
and the editor work as usual, and a change sends it sorted; a week with two
points at the same time on one day stays read-only (the later one read
counts for the current level). A hot water day may be left without switch
points as well, like the heating schedules: the whole week is
sent once and read back, and the week view shows such a day with the level of
the day before, as the app does (expected, untested). A week without any
switch point is not sent.

The hot water program of a room controller can be reset to the controller's
default program after a confirmation, like the app; the content of the
default program is decided by the controller (expected, untested). The week
is read fresh first, then one `DELETE` of
`/dhwCircuits/dhw1/programs/pg1/week` is sent, never repeated, and the week is
read back. A changed, validly readable week confirms the reset; when the week
stays as it was, the dialog says that it probably already was the default
program. Changes not saved yet are discarded.
Only program 1 is changed; unknown levels or fields keep the
program read-only. A hot water week derived from the heating week, as the
EasyControl and MyMode apps offer, is not provided; edit the hot water week
directly. The program applies while the hot water follows its own
program; this mode is not changed here.

Adding and deleting heating points and changing the hot water program are
tested with simulated data only and are expected, untested on a real
controller.

## Write confirmation and remaining limits

I reread live metadata before scalar commands. Program selection rereads
the offered program IDs. Schedule editing rereads the week and the target
day and compares them with the displayed version. A detected app change
stops the write. Polling and writes share the coordinator lock.

Every operation sends each request at most once and checks the resulting
resource.
A lost response is resolved by bounded read-back, without repeating the
PUT. Authentication failures and rate limits stop the operation. An
unconfirmed schedule becomes unavailable until a regular poll recovers it;
an unconfirmed selection keeps its last value shown while it awaits
confirmation, as every control does (see
[heating controls](heating-controls.md)). There is no documented atomic
compare-and-swap mechanism;
a simultaneous external write after preflight remains possible.

The diagnostics report RRC availability and format eligibility without
temperatures, schedules, user names or extra cloud requests. Canonical zone and
program paths remain identifiable; unknown dynamic IDs are redacted. They
distinguish editing existing points from adding new points.

I test these contracts with synthetic multi-zone data, simulated errors,
concurrent edits, native HA dialogs and an actual local HTTP endpoint.
An anonymized fixture records the read structure observed on a
TC100.2. On a TC100.2, the mode, the manual setpoint, the temporary
setpoint and the program selection have been written with this integration;
editing switch points on a physical RRC device remains
unverified.

## Room controllers of the RRC 2.0 platform

The TC100.2 belongs to a platform that the cloud reports as product type
`RRC 2.0`; room controllers such as the CT200 belong to it as well. The
integration recognises such a controller only by its resources: a reported
device type `rrc2`, the product type `RRC 2.0` in `/gateway/productType`, or
RRC zones. It never decides by a model name, and a gateway is offered in the
setup whatever its device type. A gateway without a name gets the device name
"Room controller"; its model comes from the product type the cloud reports.

On such a controller the discovery behaves as follows:

- **Lists first.** `/zones/list`, `/programs/list` and `/devices/list` are
  read before every other pending path, within the same limits.
- **Device tree.** Of the `/devices` tree only the device list, for each
  listed device its `versionFirmware` (at most 64 devices) and the known
  setting leaves of its type are read. The probes of other device families
  are not requested. The setting leaves come last, leaf by leaf over all
  devices, and have a cap of their own of 192 paths outside the 512. On a
  TC100.2 with nine radio devices the device tree used 206 of the 512 reads
  without this limit.
- **Missing paths.** These controllers answer HTTP 500 for a path they do not
  have. A 500 answer to a catalog or optional probe is taken as "missing"
  and does not count towards the three 5xx answers in a row that end the
  discovery. Roots, advertised references and a failing request as a whole
  keep that rule. A device list that got no answer is searched again like
  the program list.
- **Never read.** `/devices/devN` (it holds the radio key `dlk` and the radio
  identifier `sgtin` of each device), `/devices/productLookup`, every
  `homematicip` subtree, `/gateway/userPassword`, `/gateway/user/*`,
  `/gateway/installer/*`, `/system/location/*` and
  `/system/autoAway/users/*` (list and user names) are never requested, stored, polled or
  exported, on any gateway. A stored inventory of an earlier release that
  still holds them drops them when it is loaded.

### Radio devices

Every device in `/devices/list` except the controller's own entry becomes its
own Home Assistant device below the controller (`via_device`). Its identifier is
the gateway and the list ID (`<gateway>:devices:device<id>`), never a radio
identifier. A new device takes the name given in the app; without one it is
named after its type and list ID, for example "Radiator thermostat 2". Its zone
name is suggested as its area. The model is the functional type: room
controller, radiator thermostat, room thermostat, battery room thermostat,
underfloor heating actuator, radio repeater, heat generator link, radio
receiver, or radio device for any other type.

| Value | Entity | Default |
|---|---|---|
| `battery` `low` / `ok` / `unknown` | Binary sensor "Battery low" (on, off, unknown) | enabled, diagnostic |
| `signal` 0 to 100 | Sensor "Radio signal" in % | disabled, diagnostic |
| `/devices/device<id>/versionFirmware` | Firmware version on the device page and sensor "Firmware version" | disabled, diagnostic |

An entity exists only for a value the device reports. The list is read
hourly. A temporary failure keeps the last state within its validity; a
list that is no longer answered makes the devices unavailable. Radio devices
are paired and removed on the controller or in the EasyControl or MyMode app:
pairing needs the device's radio key, which the integration never reads. The
valve readings,
the valve problem sensor and the device settings (child lock, temperature
offset, open window sensitivity) are described in
[room controllers](room-controllers.md#radio-devices); they are expected,
untested.

### Sign-in

These controllers use the same cloud and the same SingleKey ID as the other
heating apps. Sign in with the SingleKey ID of the app in which the
controller is set up, and choose the brand of that app in the setup. The
integration uses its usual sign-in and asks for no further rights; whether
that sign-in reads a CT200 is still to be confirmed. If it does not, the
diagnostics show `access_reason: scope_or_permission_denied`.

### Local access and older firmware

There is no local access for these room controllers. No local interface is
documented for them, and the published local interface covers only the
K40 RF gateway. If a K40 gateway is also
present, its local access stays independent of the room controller.

A room controller with older firmware talks to a different cloud service and
does not appear in the device list of the account. It appears once its
firmware has been updated and it has been set up in the current app with the
SingleKey ID; the setup's "no devices" message says so.

### What is confirmed

The zones of a TC100.2 have been read with this integration (issue 113), and
its manual/schedule mode and manual setpoint have been changed with it. The
same TC100.2 also confirmed the program selection on every zone, the
temporary setpoint with its clear button, advancing the next switch point,
the open window detection of a zone, a one-day absence, the hot water mode,
the boost and the away mode, and its radio devices appear with their battery
and valve state (issue 122); [room controllers](room-controllers.md) lists each function
with its status. The other functions are untested: they are
built on constructed data and the anonymized device tree of a TC100.2. The
diagnostics report `rrc_profile.confirmation: partly_confirmed` and mark
every function group without a confirmed function
`confirmation: unconfirmed`. A synthetic
fixture with 11 zones, 12 radio devices and 24 programs
(`tests/fixtures/contracts/rrc/ct200-shapes.json`) checks the discovery
budget, the devices and the privacy rules from discovery to the entities.

<!-- site:de -->

## Deutsch

Ich habe eigene Anzeigen und Bedienelemente für RRC-Zonen sowie einen Editor für
die Heiz- und Warmwasserprogramme ergänzt. Diese Funktionen setzen passende
Ressourcen am ausgewählten PointT-Gateway voraus. Damit ist keine Unterstützung
jedes Geräts nachgewiesen, das mit einem RRC-Regler verkauft wird. An einem
TC100.2 sind die Zonenanzeigen, die Betriebsart, der manuelle und der
vorübergehende Sollwert, die Programmauswahl und das Vorziehen des nächsten
Schaltpunkts bestätigt (siehe
[Raumregler](room-controllers.md#was-bestätigt-ist)); das Bearbeiten von
Schaltpunkten und andere Modelle brauchen noch eine Bestätigung am Gerät.

### Discovery und Lesewerte

RRC verwendet `/zones/zn{id}`, unabhängig von `/zones/zone{id}` bei
ConnectKey. Die IDs entnehme ich gemeldeten Referenzen oder dem `value`-Array
eines geprüften `zoneArray` unter `/zones/list`. Erst danach frage ich
`/programs` und `/programs/list` ab. Programm-IDs stammen aus Referenzen oder
dem gemeldeten `programArray`. Ich durchsuche keinen Bereich geratener
Geräte- oder Programm-IDs. Räume werden in der App EasyControl oder MyMode
oder am Regler angelegt und gelöscht (ein Raumname lässt sich auch hier
ändern, siehe [Raumregler](room-controllers.md#zonen)); neue Räume erscheinen nach
der nächsten Discovery, zum Beispiel nach dem Neuladen der Integration.

Bekannte Zonenfelder und die Wochenressource jedes gemeldeten Programms werden
auch dann abgefragt, wenn ihr Verzeichnis 403, 404 oder 406 liefert. Die
Discovery behält ihre Grenzen von 30 Pfaden je Batch, 512 Pfaden insgesamt
und acht Ebenen. Erfolgreich gefundene Werte erholen sich über das normale
Abfragen. Fehlgeschlagene optionale Proben werden nicht zu wiederkehrenden
Anfragen. Tagesressourcen werden beim Bearbeiten gelesen, statt zusätzlich zu
jeder Woche sieben Tage abzufragen.

| Zonen-Endung | Bedeutung | Bedienung |
|---|---|---|
| `temperatureActual` | Gemessene Raumtemperatur | Anzeige |
| `temperatureHeatingSetpoint` | Aktuelles Heizziel | Anzeige |
| `manualTemperatureHeating` | Gespeichertes manuelles Heizziel | Zahl |
| `clockOverride/temperatureHeating` | Vorübergehendes Heizziel | Anzeige |
| `userMode` | Manueller Betrieb oder Zeitprogramm | Auswahl |
| `clockProgram` | Gewählte Programm-ID | Auswahl aus der aktuellen Programmliste; `0` löst die Zone von ihrem Zeitprogramm |

Ich erhalte die Genauigkeit der Temperaturen. Ich akzeptiere die geprüften
Schreibweisen der Einheit Celsius `C`, `°C` und `ºC`, ohne die
Umrechnungsregeln anderer Familien zu übernehmen. Falsche oder fehlerhafte
Kennzeichen `used`/`available`, ungültige Werte, numerische Fehlermarker und
unpassende Formen ergeben keine nutzbare Lesung. Die gemessene
Raumtemperatur (`temperatureActual`) und das aktive Ziel
(`temperatureHeatingSetpoint`) werden auch mit `used` falsch und außerhalb
ihrer gemeldeten `minValue`/`maxValue` angezeigt; Fehlermarker, `available`
falsch und Werte außerhalb von -50 bis 100 °C ergeben keine. Ein
`userMode` mit `used` falsch wird angezeigt und bietet keine Änderung an,
und mit einer unbekannten Betriebsart bleibt das Klima der Zone ohne
Betriebsart sichtbar. Ich akzeptiere außerdem die exakten Zeichenketten
`"true"` und `"false"`, die der TC100.2 sendet; andere Schreibweisen und
Zahlen bleiben fehlerhaft. Gemessene Temperatur und aktives Ziel sind
standardmäßig aktiviert; die übrigen Lese-Spiegel sind optional. Die
Bedienelemente haben eigene stabile IDs.

Ein Zonenname aus `/zones/zn{id}/name` steht vor den Entitätsnamen der Zone.
Der Regler sendet ihn in Base64: Kanonisches Base64, das sich zu druckbarem
UTF-8-Text dekodieren lässt, zeige ich dekodiert, jeden anderen Text
unverändert, und ein leerer oder nicht druckbarer Name wird zu
„RRC-Zone {id}“. Nur die Namen ändern sich; Entitäts-IDs und eindeutige IDs
bleiben. Programmnamen und die Namen in `/zones/list` und `/programs/list`
werden nicht verwendet.

Geschrieben werden können nur angebotene, bekannte Optionen `manual` und
`clock`. Sendet der Regler für `userMode` gar keinen Schlüssel
`allowedValues`, wie der TC100.2, biete ich genau `manual` und `clock` an;
eine andere aktuelle Betriebsart lässt die Auswahl nicht verfügbar. Eine
leere oder abweichende Liste behält die strengen Regeln. Eine Betriebsart,
die mit `used` wahr und `available` falsch gemeldet wird, ist vom Regler
gesperrt, zum Beispiel während die Anlage kühlt: Die Auswahl zeigt weiter die
aktuelle Betriebsart, und eine Änderung wird mit eigener Meldung abgelehnt,
bevor etwas gesendet wird. Das gilt nur für `userMode`; andere Felder mit
`available` falsch bleiben nicht verfügbar.

Das manuelle Ziel verwendet die aktuellen Grenzen und die angebotene
Schrittweite dieser Ressource. Ohne Schrittweite gilt in der Oberfläche ein
Schritt von 0,5 °C; das belegt keine zusätzliche Regel der API. Das Ändern
eines manuellen Ziels ändert nicht zugleich die Betriebsart. Das Ändern des
gewählten Programms schaltet die Zone nicht in den Zeitbetrieb. Mit der
Option 0 (kein Zeitprogramm) lässt sich eine Zone von ihrem Heizprogramm
lösen, wie in der App; eine Zone, die schon 0 meldet, zeigt diese
Option statt eines unbekannten Zustands (erwartet, ungetestet). Angeboten
wird die Option, wenn der Regler die Auswahl als schreibbar mit einem
`minValue` von 0 meldet, wie es ein TC100.2 und ein CT200 tun, oder ganz ohne
`minValue` (nur ein ausdrücklicher `minValue` über 0 lässt sie weg), oder
wenn die Zone 0 liest; gesendet wird sie als `0.0` und danach zurückgelesen. Was der
Regler dann mit der Zone macht, ist nicht bestätigt. Eine Zone im manuellen
Betrieb (`used` falsch) zeigt weiter ihr Programm. Auf Raumreglern der
Plattform RRC 2.0 setzt und hebt das Zonen-Klima außerdem einen
vorübergehenden Sollwert bis zum nächsten Schaltpunkt auf; diese Funktionen
und was davon bestätigt ist, beschreibt [Raumregler](room-controllers.md#zonen).

### Wochenprogramm bearbeiten

Öffne in der Integration **Konfigurieren** und dann
**Zeitprogramme Raumregler**. Wähle Programm, Wochentag und einen vorhandenen
Schaltpunkt. Der Dialog nimmt Stunden und Minuten an, ein Feld für Sekunden
gibt es nicht. Programm-IDs kennzeichnen gemeinsam genutzte Zeitprogramme;
eine Änderung betrifft alle Zonen, die das Programm nutzen. Die Namen der
Wochentage und die Feldbeschriftungen folgen der Sprache des
Home-Assistant-Profils, auch wenn sie von der Systemsprache abweicht.

Das geprüfte Format ist `weekProgram` mit einem `value`-Array. Jeder Punkt
hat `d` (`Mo Tu We Th Fr Sa Su`), `t` (Minuten seit Mitternacht) und `Th`
(Celsius) und kann `name` haben, eine ganze Zahl. `week` liefert alle
Wochentage. Ein Tagesprogramm (`dayProgram`) darf `d` weglassen; sein
Wochentag ist dann der seines Pfads. Ein Tag wird über den passenden
kleingeschriebenen englischen Pfad geschrieben, etwa `/programs/pg3/monday`,
mit einem Inhalt der Form `{"value":[{"d":"Mo","t":425,"Th":21.5}]}`: jeder
Punkt dieses Tages mit `d`, `t` und `Th`, ohne `name`. Das ist ein
synthetisches Formatbeispiel, keine empfohlene Einstellung.

Die Form mit `name` und die Tagesprogramme ohne `d` sind die, die ein
TC100.2 gemeldet hat. Das Lesen ist an diesen Meldungen geprüft, das
Schreiben ist erwartet, ungetestet. Vor der Änderung und beim Zurücklesen
vergleicht die Integration nur Tag, Uhrzeit und Temperatur jedes Punkts; ein
abweichendes `name` hält die Änderung nicht auf und wird nicht gesendet.

Der Editor erlaubt das geprüfte Fünf-Minuten-Raster und 5 bis 30 °C in
Schritten von 0,5 °C. Er ändert einen vorhandenen Punkt und erhält die
übrigen Punkte dieses Tages. Er fügt einem Tag auch einen
Punkt hinzu (Vorgabe 12:00 und 15 °C; fünf Minuten später, solange die Zeit
belegt ist) und löscht einen. Ein Tag hat höchstens sechs Punkte: eine feste
Grenze, keine vom Regler gemeldete. Mehrere Schaltpunkte eines Heizprogramms
eines Raumreglers lassen sich auf einmal löschen, bis zum leeren Tag, wie in
der App; was der Regler an einem Tag ohne Schaltpunkte macht, ist nicht
bestätigt (erwartet, ungetestet). Der Tag wird dann als `{"value": []}`
gesendet, und ein leerer Tag oder eine Woche ganz ohne Schaltpunkt lässt sich
wieder füllen. Jede Änderung zeigt den Tag vorher und nachher und sendet dann
den ganzen Tag einmal. Ein Tag eines Heizprogramms eines Raumreglers lässt
sich auf andere Tage kopieren; die ganze Woche wird einmal als
`PUT /programs/pgN/week` gesendet (jeder Punkt als `{d, t, Th}`, sortiert,
ohne `name`) und zurückgelesen, wie in der App (erwartet, ungetestet). Die
Woche wird vorher frisch gelesen, sodass eine Änderung an einem beliebigen
Tag in der App das Kopieren stoppt.

An einem Raumregler mit Wärmepumpe weist der Dialog darauf hin, wenn ein
Schaltpunkt um 2 K oder mehr vom ersten Schaltpunkt der Woche abweicht, weil
große Absenkungen Effizienz kosten können. Verglichen wird
immer mit dem ersten Schaltpunkt der Woche (Montag zuerst), nicht mit dem
vorherigen; der Hinweis erscheint auch schon vor dem Speichern, wenn erst die
Änderung ihn auslöst. Er ist nur ein Hinweis und ändert nichts an dem, was
gesendet wird. Eine Hybridanlage, ein Kessel oder eine unbekannte
Wärmequelle bekommt keinen Hinweis.

Heizprogramme eines Raumreglers lassen sich anlegen, umbenennen, kopieren und
löschen, wie in der App; Löschen fragt nach und ändert die Zonen nicht, die
das Programm nutzen (erwartet, ungetestet). Auch das einzige Programm eines
Reglers lässt sich löschen, nach einer zweiten Rückfrage, die die Zonen nennt,
die dann ohne Programm sind; aus der leeren Liste lässt sich danach ein neues
Programm anlegen. Angeboten wird das nur, solange die Programmliste gültig
lesbar ist (auch leer) und der Regler den Namen jedes gelisteten
Programms als schreibbar meldet (`/programs/pgN/name`), weil Anlegen und
Löschen kein eigenes Kennzeichen haben. Ein neues Programm wird mit
`POST /programs` und seinem Namen angelegt, mit `PUT /programs/pgN/name`
umbenannt und mit `DELETE /programs/pgN` gelöscht; eine Kopie legt ein
Programm an und schreibt dann einmal die Woche des Originals. Jede Anfrage
wird einmal gesendet und zurückgelesen; ein Anlegen, das offen bleibt, sperrt
das nächste, bis die Liste das Programm zeigt oder zehn Minuten vergangen
sind, und eine Kopie, deren Woche scheitert, behält das neue Programm, ohne
etwas zu löschen oder zu wiederholen: Der Dialog endet dann auf einer Seite,
die das sagt, statt die Kopie erneut zum Senden anzubieten. Namen werden als
Base64 ihres UTF-8-Texts gesendet. Wie in der App wird ein Name über 32 Byte
gekürzt, nie mitten in einem Zeichen (ein Umlaut oder ein Emoji mit seinen
Verbindern, seinem Hautton oder seiner Flagge bleibt ganz oder entfällt), und
danach wird der gespeicherte Name gezeigt; ein leerer oder nicht druckbarer
Name wird abgelehnt. Ein vorgeschlagener Name für eine Kopie behält seine
Nummer innerhalb der 32 Byte. Höchstens 24 Programme werden angelegt, die
Grenze der App. Nach einem Anlegen oder Löschen, dessen Anfrage hinausging,
wird die Anlage erneut durchsucht, damit Woche und Name eines neuen Programms
gelesen werden; eine Änderung, die schon vor dem Senden abgelehnt wurde, löst
keine Suche aus. Pausiert der Cloud-Zugang gerade, folgt die Suche nach dem
Ende der Pause, und mehrere Änderungen in dieser Zeit führen zu einer Suche.
Eine gescheiterte Suche wird nach 5 Minuten wiederholt, dann nach 15 Minuten,
einer Stunde und längeren Wartezeiten. Leere, unsortierte, doppelte oder
erweiterte Formate bleiben unverändert. Ein Schaltpunkt, dessen Zeit eine
ganze Zahl mit Dezimalpunkt ist (`360.0`) oder außerhalb des Tages liegt
(auf 00:00 oder 23:59 begrenzt gezeigt), oder dessen Temperatur außerhalb von
5 bis 30 °C liegt, wird wie gelesen gezeigt; ein solches Programm bleibt nur
lesbar und wird nie geschrieben, auch nicht durch das Kopieren eines Tages.
Unterstützte lesbare Formate lassen sich ansehen; unbekannte Felder, ein anderer Punktschlüssel als `d`, `t`,
`Th` und `name` oder ein `name`, der keine ganze Zahl ist, verhindern das
Bearbeiten und überstehen ein unverändertes Einlesen und Ausgeben. Eine nicht
unterstützte Form wird nicht als gültiges Zeitprogramm dargestellt.

Das sind wiederkehrende Uhrzeiten der Ortszeit, ohne Kalenderdatum und ohne
Umrechnung in UTC. Ein gespeicherter Sonntag 02:30 bleibt 02:30, unabhängig von
der Zeitzone von Home Assistant. Wie der Regler während einer Zeitumstellung
schaltet, muss noch am Gerät bestätigt werden. Ein Tag ohne Punkte wird nicht
als ausgeschaltete Heizung bezeichnet. Der Urlaubskalender und sein
vorhandener Dialog behalten ihre eigene Bedeutung.

Die Programmansicht zeigt die Woche außerdem als nur lesende Tabelle
(Wochenansicht); ein Tag ohne Punkte ist als solcher gekennzeichnet.

#### Warmwasser-Wochenprogramm

Derselbe Dialog listet das Warmwasser-Wochenprogramm des Reglers
(`/dhwCircuits/dhw1/programs/pg1/week`, Punkte `{d, t, dhw}`), wo es sich
ändern lässt, und bearbeitet es mit den Schritten der Heizprogramme: ein
Entwurf der ganzen Woche, vorher und nachher, ein PUT der ganzen Woche als
`{"value": [...]}`, zurückgelesen mit dem RRC-Zeitprogramm. Die Stufen sind
Programmstufen (hoch, aus, niedrig, eco), keine Temperaturen: Neue Punkte
erhalten `high` oder `off`; `low` und `eco` bleiben dort, wo das Programm
sie schon nutzt (ihre Bedeutung hängt vom Wärmeerzeuger ab). An einem
Raumregler mit Wärmepumpe (keine Hybridanlage) lassen sich neue
Warmwasser-Schaltpunkte auch auf Eco und Eco+ setzen, wie in der App
(erwartet, ungetestet); der Dialog nennt die Stufen dann Aus, Eco (`low`),
Eco+ (`eco`) und Komfort (`high`). Bei einer Hybridanlage, einem Kessel oder
einer unbekannten Wärmequelle erhalten neue Punkte nur `high` oder `off`. Eine
gelesene Stufe bleibt, wie sie gelesen wurde (`Off` bleibt `Off`). Sechs
Punkte pro Tag (feste Grenze) und Fünf-Minuten-Zeiten. Eine Warmwasserwoche,
die der Regler ungeordnet meldet, wird beim Lesen nach Tag und Zeit sortiert,
sodass die aktuelle Stufe und der Editor wie gewohnt funktionieren, und eine
Änderung sendet sie sortiert; eine Woche mit zwei Punkten zur selben Zeit an
einem Tag bleibt nur lesbar (für die aktuelle Stufe zählt der später
gelesene). Auch ein Warmwassertag darf ohne Schaltpunkte bleiben, wie bei den Heizprogrammen: Die ganze Woche
wird einmal gesendet und zurückgelesen, und die Wochenansicht zeigt
einen solchen Tag mit der Stufe des Vortags, wie die App (erwartet,
ungetestet). Eine Woche ganz ohne Schaltpunkt wird nicht gesendet.

Das Warmwasserprogramm eines Raumreglers lässt sich nach einer Rückfrage auf
das Standardprogramm des Reglers zurücksetzen, wie in der App; was das
Standardprogramm enthält, entscheidet der Regler (erwartet, ungetestet). Die
Woche wird vorher frisch gelesen, dann wird einmal `DELETE` auf
`/dhwCircuits/dhw1/programs/pg1/week` gesendet, nie wiederholt, und die Woche
zurückgelesen. Eine geänderte, gültig lesbare Woche bestätigt das
Zurücksetzen; bleibt die Woche, wie sie war, sagt der Dialog, dass es
wahrscheinlich schon das Standardprogramm war. Noch nicht gespeicherte
Änderungen werden verworfen. Geändert wird nur Programm 1; unbekannte Stufen
oder Felder lassen das Programm nur lesbar. Eine aus der Heizwoche
abgeleitete Warmwasserwoche, wie sie die Apps EasyControl und MyMode
anbieten, gibt es nicht; bearbeite die Warmwasserwoche direkt. Das Programm
gilt, solange das Warmwasser seinem eigenen Programm folgt; diese
Betriebsart wird hier nicht geändert.

Hinzufügen und Löschen von Heizpunkten und das Ändern des Warmwasserprogramms
sind nur mit simulierten Daten geprüft und an einem echten Regler erwartet,
ungetestet.

### Schreibbestätigung und verbleibende Grenzen

Vor skalaren Befehlen lese ich die aktuellen Metadaten erneut. Die
Programmauswahl liest die angebotenen Programm-IDs erneut. Das Bearbeiten
eines Zeitprogramms liest Woche und Zieltag erneut und vergleicht sie mit
dem angezeigten Stand. Eine erkannte Änderung in der App stoppt das
Schreiben. Abfragen und Schreibzugriffe teilen sich die Sperre des
Koordinators.

Jeder Vorgang sendet jede Anfrage höchstens einmal und prüft die Ressource
danach. Eine verlorene Antwort wird durch begrenztes Zurücklesen geklärt,
ohne den PUT zu wiederholen. Anmeldefehler und Anfragelimits beenden den
Vorgang. Ein unbestätigtes Zeitprogramm oder eine unbestätigte Auswahl wird
nicht verfügbar, bis eine reguläre Abfrage sie wiederherstellt. Es gibt
keinen dokumentierten atomaren Vergleichen-und-Tauschen-Mechanismus; ein
gleichzeitiger fremder Schreibzugriff nach der Vorprüfung bleibt möglich.

Die Diagnose meldet die Verfügbarkeit von RRC und die Eignung der Formate ohne
Temperaturen, Zeitprogramme, Benutzernamen oder zusätzliche Cloud-Anfragen.
Kanonische Zonen- und Programmpfade bleiben erkennbar, unbekannte dynamische IDs
werden geschwärzt. Sie unterscheidet das Bearbeiten vorhandener Punkte vom
Hinzufügen neuer Punkte.

Ich prüfe diese Verträge mit synthetischen Daten mehrerer Zonen, simulierten
Fehlern, gleichzeitigen Bearbeitungen, nativen HA-Dialogen und einem echten
lokalen HTTP-Endpunkt. Eine anonymisierte Fixture hält die an einem TC100.2
beobachtete Lesestruktur fest. An einem TC100.2 wurden Betriebsart, manueller
Sollwert, vorübergehender Sollwert und Programmauswahl mit dieser Integration
geschrieben; das Bearbeiten von Schaltpunkten an einem echten
RRC-Gerät ist weiterhin nicht bestätigt.

### Raumregler der Plattform RRC 2.0

Der TC100.2 gehört zu einer Plattform, die die Cloud als Produkttyp
`RRC 2.0` meldet; auch Raumregler wie der CT200 gehören dazu. Die Integration
erkennt einen solchen Regler nur an seinen Ressourcen: einem gemeldeten
Gerätetyp `rrc2`, dem Produkttyp `RRC 2.0` in `/gateway/productType` oder
RRC-Zonen. Sie entscheidet nie nach einem Modellnamen, und ein Gateway wird
in der Einrichtung angeboten, gleich welchen Gerätetyp es hat. Ein Gateway
ohne Namen erhält den Gerätenamen „Raumregler“; sein Modell stammt aus dem
Produkttyp, den die Cloud meldet.

Auf einem solchen Regler verhält sich die Discovery so:

- **Listen zuerst.** `/zones/list`, `/programs/list` und `/devices/list`
  werden vor allen anderen anstehenden Pfaden gelesen, innerhalb derselben
  Grenzen.
- **Gerätebaum.** Vom Baum `/devices` werden nur die Geräteliste, für jedes
  gelistete Gerät dessen `versionFirmware` (höchstens 64 Geräte) und die
  bekannten Einstellungsblätter seines Typs gelesen. Die Proben anderer
  Gerätefamilien werden nicht abgefragt. Die Einstellungsblätter kommen
  zuletzt, Blatt für Blatt über alle Geräte, und haben eine eigene Obergrenze
  von 192 Pfaden außerhalb der 512. Auf einem TC100.2 mit neun Funkgeräten
  verbrauchte der Gerätebaum ohne diese Grenze 206 der 512 Lesungen.
- **Fehlende Pfade.** Diese Regler antworten mit HTTP 500 auf einen Pfad, den
  sie nicht haben. Eine 500-Antwort auf eine Katalog- oder optionale Probe
  gilt als „fehlt“ und zählt nicht zu den drei 5xx-Antworten in Folge, die die
  Discovery beenden. Wurzelpfade, angebotene Referenzen und eine als Ganzes
  fehlschlagende Anfrage behalten diese Regel. Eine Geräteliste, die keine
  Antwort bekam, wird wie die Programmliste erneut gesucht.
- **Nie gelesen.** `/devices/devN` (es enthält den Funkschlüssel `dlk` und
  die Funkkennung `sgtin` jedes Geräts), `/devices/productLookup`, jeder
  Teilbaum `homematicip`, `/gateway/userPassword`, `/gateway/user/*`,
  `/gateway/installer/*`, `/system/location/*` und
  `/system/autoAway/users/*` (Liste und Benutzernamen) werden auf keinem
  Gateway abgefragt, gespeichert, regelmäßig gelesen oder exportiert. Ein
  gespeicherter Bestand einer früheren Version, der sie noch enthält,
  verwirft sie beim Laden.

#### Funkgeräte

Jedes Gerät in `/devices/list` außer dem eigenen Eintrag des Reglers wird ein
eigenes Home-Assistant-Gerät unter dem Regler (`via_device`). Seine Kennung
besteht aus Gateway und Listen-ID (`<gateway>:devices:device<id>`), nie aus
einer Funkkennung. Ein neues Gerät erhält den in der App vergebenen Namen; ohne
einen solchen wird es nach seinem Typ und seiner Listen-ID benannt, zum Beispiel
„Heizkörperthermostat 2“. Sein Zonenname wird als Bereich vorgeschlagen. Das
Modell ist der funktionale Typ: Raumregler, Heizkörperthermostat,
Raumthermostat, Batterie-Raumthermostat, Fußbodenheizungs-Stellantrieb,
Funk-Repeater, Wärmeerzeuger-Anbindung, Funkempfänger oder Funkgerät bei jedem
anderen Typ.

| Wert | Entität | Standard |
|---|---|---|
| `battery` `low` / `ok` / `unknown` | Binärsensor „Batterie schwach“ (ein, aus, unbekannt) | aktiviert, Diagnose |
| `signal` 0 bis 100 | Sensor „Funksignal“ in % | deaktiviert, Diagnose |
| `/devices/device<id>/versionFirmware` | Firmwareversion auf der Geräteseite und Sensor „Firmwareversion“ | deaktiviert, Diagnose |

Eine Entität gibt es nur für einen Wert, den das Gerät meldet. Die Liste wird
stündlich gelesen. Ein vorübergehender Fehler behält den letzten Zustand
innerhalb seiner Gültigkeit; eine Liste, die nicht mehr beantwortet wird,
macht die Geräte nicht verfügbar. Funkgeräte werden am Regler oder in der App
EasyControl bzw. MyMode angelernt und entfernt: Das Anlernen braucht den
Funkschlüssel des Geräts, den die Integration nie liest. Die Ventilwerte, der
Sensor für Ventilprobleme und die Geräteeinstellungen (Kindersicherung,
Temperatur-Offset, Empfindlichkeit der Fenster-offen-Erkennung) beschreibt
[Raumregler](room-controllers.md#funkgeräte); sie sind erwartet, ungetestet.

#### Anmeldung

Diese Regler verwenden dieselbe Cloud und dieselbe SingleKey ID wie die
anderen Heizungs-Apps. Melde dich mit der SingleKey ID der App an, in der der
Regler eingerichtet ist, und wähle in der Einrichtung die Marke dieser App.
Die Integration verwendet ihre übliche Anmeldung und verlangt keine weiteren
Rechte; ob diese Anmeldung einen CT200 liest, muss noch bestätigt werden.
Wenn nicht, zeigt die Diagnose `access_reason: scope_or_permission_denied`.

#### Lokaler Zugang und ältere Firmware

Für diese Raumregler gibt es keinen lokalen Zugang. Für sie ist keine lokale
Schnittstelle dokumentiert, und die veröffentlichte lokale Schnittstelle
umfasst nur das Gateway K40 RF. Ist zusätzlich ein K40-Gateway vorhanden,
bleibt dessen lokaler Zugang unabhängig vom Raumregler.

Ein Raumregler mit älterer Firmware spricht mit einem anderen Cloud-Dienst und
erscheint nicht in der Geräteliste des Kontos. Er erscheint, sobald seine
Firmware aktualisiert und er in der aktuellen App mit der SingleKey ID
eingerichtet wurde; die Meldung „keine Geräte“ der Einrichtung sagt das.

#### Was bestätigt ist

Die Zonen eines TC100.2 wurden mit dieser Integration gelesen (Issue 113),
und seine Betriebsart (manuell/Zeitprogramm) und sein manueller Sollwert
wurden damit geändert. Derselbe TC100.2 hat außerdem die Programmauswahl auf
jeder Zone, den vorübergehenden Sollwert mit seiner Taste zum Aufheben, das
Vorziehen des nächsten Schaltpunkts, die Fenster-offen-Erkennung einer Zone,
eine eintägige Abwesenheit, die Warmwasser-Betriebsart, den Boost und den
Abwesenheitsmodus bestätigt, und seine Funkgeräte erscheinen mit ihrem Batterie- und
Ventilzustand (Issue 122); [Raumregler](room-controllers.md) nennt
jede Funktion mit ihrem Stand. Die übrigen Funktionen sind
ungetestet: Sie beruhen auf konstruierten Daten und dem anonymisierten
Gerätebaum eines TC100.2. Die Diagnose meldet
`rrc_profile.confirmation: partly_confirmed` und kennzeichnet jede
Funktionsgruppe ohne bestätigte Funktion mit `confirmation: unconfirmed`. Eine synthetische Fixture mit
11 Zonen, 12 Funkgeräten und 24 Programmen
(`tests/fixtures/contracts/rrc/ct200-shapes.json`) prüft das
Discovery-Budget, die Geräte und die Datenschutzregeln von der Discovery bis
zu den Entitäten.
