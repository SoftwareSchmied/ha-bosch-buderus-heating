<!-- site:en -->

# RRC zones and heating schedules

I added separate RRC zone readings, controls and an editor for the heating
and hot water schedules. These functions require compatible resources from
the selected PointT gateway. They do not establish support for every device
marketed with an RRC controller. The read structure (flags, types, units and
limits) has been observed on a TC100.2 with read-only requests;
writes and other models still need physical confirmation.

## Discovery and readings

RRC uses `/zones/zn{id}`, independently of ConnectKey's `/zones/zone{id}`.
I obtain IDs from reported references or the `value` array of a validated
`zoneArray` at `/zones/list`. Only then do I probe `/programs` and
`/programs/list`. Program IDs come from references or the reported
`programArray`. I do not scan a range of guessed device or program IDs.
Rooms are created, renamed and deleted in the EasyControl or MyMode app or on
the controller; new rooms appear after the next discovery, for example after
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
Since 0.9.3 the measured room temperature (`temperatureActual`) and the
active target (`temperatureHeatingSetpoint`) are shown also with `used`
false and outside their reported `minValue`/`maxValue`; error markers,
`available` false and values outside -50 to 100 °C still give none. A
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
schedule), like the app; a zone that already reports 0 now shows this option
instead of an unknown state (expected, untested). The option is offered when
the controller reports the selection as writable with a `minValue` of 0, as a
TC100.2 and a CT200 do, or when the zone reads 0; it is sent as `0.0` and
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
day. Since 0.9.2-beta.2 it also adds a point to a day (default 12:00 and 15 °C;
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
switch point differs from the week's first switch point by 2 K or more, like
the app, as large setbacks can cost efficiency. The comparison is always with
the first switch point of the week (Monday first), not with the one before;
the note also shows before a change is saved when only the change brings it.
It is only a note and changes nothing that is sent. A hybrid system, a boiler
or an unknown heat source gets no note.

Room controller heating schedules can be created, renamed, copied and
deleted, like the app; deleting asks for confirmation and does not change the
zones that use the schedule (expected, untested). The only schedule of a
controller is not deleted, because without one no new schedule can be
created; the dialog says so and sends nothing. This is offered only while
the program list reads validly and the controller reports the name of every
listed program as writable (`/programs/pgN/name`), because creating and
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
duplicate or extended formats remain unchanged. Supported readable formats can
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
boiler or an unknown heat source the levels stay as before. A
level as read is kept as read (`Off` stays `Off`). Six points per day (fixed
limit) and five-minute times. Since 0.9.3-beta.7 a hot water day may be left
without switch points as well, like the heating schedules: the whole week is
sent once and read back, and the week view shows such a day with the level of
the day before, as the app does (expected, untested). A week without any
switch point is still not sent.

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
unconfirmed schedule or selection becomes unavailable until a regular
poll recovers it. There is no documented atomic compare-and-swap mechanism;
a simultaneous external write after preflight remains possible.

Diagnostics schema 20 reports RRC availability and format eligibility without
temperatures, schedules, user names or extra cloud requests. Canonical zone
and program paths remain identifiable; unknown dynamic IDs are redacted.
The schema distinguishes editing existing points from adding new points.

I test these contracts with synthetic multi-zone data, simulated errors,
concurrent edits, native HA dialogs and an actual local HTTP endpoint.
An anonymized fixture records the read structure observed on a
TC100.2. On a TC100.2, the mode, the manual setpoint, the temporary
setpoint and the program selection have been written with 0.9.0-alpha.4 and
0.9.0-alpha.5; editing switch points on a physical RRC device remains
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
  before alpha.5.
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
own Home Assistant device below the controller (`via_device`). Its identifier
is the gateway and the list ID (`<gateway>:devices:device<id>`), never a
radio identifier. A new device is named after its type and list ID, for
example "Radiator thermostat 2"; its zone name is suggested as its area. The
model is the functional type: room controller, radiator thermostat, room
thermostat, battery room thermostat, underfloor heating actuator, radio
repeater, heat generator link, radio receiver, or radio device for any other
type.

| Value | Entity | Default |
|---|---|---|
| `battery` `low` / `ok` / `unknown` | Binary sensor "Battery low" (on, off, unknown) | enabled, diagnostic |
| `signal` 0 to 100 | Sensor "Radio signal" in % | disabled, diagnostic |
| `/devices/device<id>/versionFirmware` | Firmware version of the device and its sensor | as before |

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
its manual/schedule mode and manual setpoint have been changed with it. With
0.9.0-alpha.5 the same TC100.2 also confirmed the program selection on every
zone, the temporary setpoint with its clear button, the open window
detection of a zone, a one-day absence, the hot water mode, the boost and the
away mode, and its radio devices appear with their battery and valve state
(issue 122); [room controllers](room-controllers.md) lists each function
with its status. The other functions of alpha.5 and every CT200 are
untested: they are built on constructed data and the anonymized device tree
of a TC100.2, and the diagnostics report
`rrc_profile.confirmation: unconfirmed`. A synthetic
fixture with 11 zones, 12 radio devices and 24 programs
(`tests/fixtures/contracts/rrc/ct200-shapes.json`) checks the discovery
budget, the devices and the privacy rules from discovery to the entities.

<!-- site:de -->

## Deutsch

Ich habe RRC-Zonen mit eigenen Anzeigen, Bedienelementen und einem Editor für
die Heiz- und Warmwasserprogramme ergänzt. Voraussetzung sind passende Ressourcen am
ausgewählten PointT-Gateway. Damit ist noch keine vollständige Unterstützung
aller Geräte mit RRC-Regelung nachgewiesen. Die gelesene Struktur (Merkmale,
Typen, Einheiten und Grenzen) wurde an einem TC100.2 mit reinen
Leseanfragen beobachtet. Am TC100.2 sind Betriebsart, manueller und
vorübergehender Sollwert sowie die Programmauswahl mit 0.9.0-alpha.4 und
0.9.0-alpha.5 geschrieben worden; das Ändern von Schaltpunkten und andere
Modelle stehen aus.

Die Zonenpfade `/zones/zn{id}` bleiben von ConnectKey-`zone{id}` getrennt.
Zonen- und Programmnummern stammen aus gemeldeten Referenzen oder geprüften
Listen. Erst ein erkannter RRC-Bedarf erlaubt die Programmsuche. Die Grenzen
von 30 Pfaden pro Batch, 512 Pfaden und acht Ebenen bleiben erhalten.
Fehlerhafte Verzeichnisse verhindern die bekannten Abfragen ihrer gemeldeten
Zone nicht. Wochenprogramme werden regulär abgefragt; einzelne Tage lese ich
erst beim Bearbeiten zusätzlich. Räume werden in der App EasyControl oder
MyMode oder am Regler angelegt, umbenannt und gelöscht; neue Räume erscheinen
nach der nächsten Erkennung, zum Beispiel nach dem Neuladen der Integration.

Raumtemperatur, aktiver Sollwert, manueller Sollwert und vorübergehender
Sollwert sind getrennte Anzeigen. Ich erhalte die gemeldete Genauigkeit und
prüfe Celsius-Einheit, Fehlerwerte und Verfügbarkeitsmerkmale. Gültig ist ein
Merkmal als JSON-Wahrheitswert oder als exakte Zeichenkette `"true"` bzw.
`"false"`, wie sie der TC100.2 sendet; andere Schreibweisen und Zahlen
bleiben ungültig. Raumtemperatur und aktiver Sollwert sind standardmäßig
aktiviert; weitere Anzeigen bleiben optional. Die Bedienelemente besitzen
eigene stabile IDs.

Der Zonenname aus `/zones/zn{id}/name` steht vor den Namen der Entitäten
dieser Zone. Der Regler sendet ihn in Base64: Gültiges Base64, das sich zu
druckbarem UTF-8-Text dekodieren lässt, zeige ich dekodiert, jeden anderen
Text unverändert; ein leerer oder nicht druckbarer Name wird zu
„RRC-Zone {id}“. Nur die Namen ändern sich, Entitäts-IDs und eindeutige IDs
bleiben. Programmnamen und die Namen in `/zones/list` und `/programs/list`
verwende ich nicht.

Die Betriebsart bietet die gemeldeten bekannten Optionen `manual` und
`clock`. Sendet der Regler für `userMode` gar kein `allowedValues`, wie der
TC100.2, biete ich genau `manual` und `clock` an; eine andere aktuelle
Betriebsart lässt die Auswahl unverfügbar.
Eine leere oder abweichende Liste behält die strengen Regeln. Meldet der
Regler die Betriebsart mit `used` wahr und `available` falsch, sperrt er sie,
etwa während die Anlage kühlt: Die Auswahl zeigt weiter die aktuelle
Betriebsart, eine Änderung wird mit eigener Meldung abgelehnt, bevor etwas
gesendet wird. Das gilt nur für `userMode`; andere Felder mit `available`
falsch bleiben unverfügbar. Der manuelle Sollwert verwendet seine eigenen aktuellen Grenzen
und die gemeldete Schrittweite. Ohne Schrittweite nutzt die Oberfläche
0,5 °C, ohne daraus eine zusätzliche API-Einschränkung abzuleiten.
Das Ändern des Sollwerts schaltet die Betriebsart nicht um. Auch eine
Programmauswahl aktiviert nicht gleichzeitig den Zeitbetrieb.
Mit der Option 0 (kein Programm) lässt sich eine Zone von ihrem Heizprogramm
lösen, wie in der App; eine Zone, die schon 0 meldet, zeigt diese Option statt
eines unbekannten Zustands (erwartet, ungetestet). Angeboten wird sie, wenn
der Regler die Auswahl als schreibbar mit einem `minValue` von 0 meldet, wie
es TC100.2 und CT200 tun, oder wenn die Zone 0 liest; gesendet wird `0.0`,
danach wird zurückgelesen. Was der Regler dann mit der Zone macht, ist nicht
bestätigt. Eine Zone im manuellen Betrieb (`used` falsch) zeigt ihr Programm
weiter.
Auf Raumreglern der Plattform RRC 2.0 setzt und hebt das Zonen-Climate
zusätzlich einen vorübergehenden Sollwert bis zum nächsten Schaltpunkt auf;
siehe [Raumregler](room-controllers.md#deutsch).

Unter **Konfigurieren**, **Zeitprogramme Raumregler** lassen sich Programm,
Wochentag und vorhandener Schaltpunkt auswählen. Uhrzeiten haben kein
Sekundenfeld. Die Wochentage und Feldtexte folgen der Profilsprache.
Programmnummern kennzeichnen gemeinsam verwendete Programme: Eine Änderung
betrifft alle zugeordneten Zonen.

Ein Punkt enthält Wochentag, Minuten seit Mitternacht und Celsius-Temperatur.
Der Editor verwendet die belegten fünf Minuten sowie 5 bis 30 °C in
0,5-°C-Schritten. Ich schreibe nur den betroffenen Tag und erhalte dessen
übrige Punkte. Seit 0.9.2-beta.2 lassen sich auch Schaltpunkte hinzufügen
(Vorgabe 12:00 und 15 °C) und löschen. Ein Tag hat höchstens
sechs Punkte; das ist eine feste Grenze, nicht eine vom Regler
gemeldete. Seit 0.9.3-beta.7 lassen sich mehrere Schaltpunkte eines
Heizprogramms auf einmal löschen, bis zum leeren Tag, wie in der App; was der
Regler an einem Tag ohne Schaltpunkte macht, ist nicht bestätigt (erwartet,
ungetestet). Der Tag wird dann als `{"value": []}` gesendet, und ein leerer
Tag oder eine Woche ohne Schaltpunkt lässt sich wieder füllen. Jede Änderung
zeigt den Tag vorher und nachher und sendet ihn dann einmal. Ein Tag eines
Heizprogramms lässt sich auf andere Tage kopieren; die ganze Woche wird einmal
als `PUT /programs/pgN/week` gesendet (jeder Punkt als `{d, t, Th}`,
sortiert, ohne `name`) und zurückgelesen, wie in der App (erwartet,
ungetestet). Die Woche wird vorher frisch gelesen, sodass eine Änderung an
einem beliebigen Tag in der App das Kopieren stoppt.

An einem Raumregler mit Wärmepumpe weist der Dialog darauf hin, wenn ein
Schaltpunkt um 2 K oder mehr vom ersten Schaltpunkt der Woche abweicht, wie
die App, weil große Absenkungen Effizienz kosten können. Verglichen wird immer
mit dem ersten Schaltpunkt der Woche (Montag zuerst), nicht mit dem
vorherigen; der Hinweis erscheint auch vor dem Speichern, wenn erst die
Änderung ihn auslöst. Er ist nur ein Hinweis und ändert nichts an dem, was
gesendet wird. Eine Hybridanlage, ein Kessel oder eine unbekannte Wärmequelle
bekommt keinen Hinweis.

Heizprogramme eines Raumreglers lassen sich anlegen, umbenennen, kopieren und
löschen, wie in der App; Löschen fragt nach und ändert die Zonen nicht, die
das Programm nutzen (erwartet, ungetestet). Das einzige Programm eines Reglers
wird nicht gelöscht, weil sich ohne Programm kein neues anlegen lässt; der
Dialog sagt das und sendet nichts. Angeboten wird das nur, solange
die Programmliste gültig lesbar ist und der Regler den Namen jedes gelisteten
Programms als beschreibbar meldet (`/programs/pgN/name`), weil Anlegen und
Löschen kein eigenes Kennzeichen haben. Ein neues Programm entsteht mit
`POST /programs` und seinem Namen, umbenannt wird mit
`PUT /programs/pgN/name`, gelöscht mit `DELETE /programs/pgN`; eine Kopie
legt ein Programm an und schreibt dann einmal die Woche des Originals. Jede
Anfrage wird einmal gesendet und zurückgelesen; ein Anlegen, das offen bleibt,
sperrt das nächste, bis die Liste das Programm zeigt oder zehn Minuten
vergangen sind, und eine Kopie, deren Woche scheitert, behält das neue
Programm, ohne etwas zu löschen oder zu wiederholen: Der Dialog endet dann auf
einer Seite, die das sagt, statt die Kopie erneut zum Senden anzubieten. Namen werden als Base64
ihres UTF-8-Texts gesendet. Wie in der App wird ein Name über 32 Byte
gekürzt, nie mitten in einem Zeichen (ein Umlaut oder ein Emoji mit
Verbindern, Hautton oder Flagge bleibt ganz oder entfällt), und danach der
gespeicherte Name gezeigt; ein leerer oder nicht druckbarer Name wird
abgelehnt. Ein vorgeschlagener Name für eine Kopie behält seine Nummer
innerhalb der 32 Byte. Höchstens 24 Programme werden angelegt, die Grenze der App. Nach
einem Anlegen oder Löschen, dessen Anfrage hinausging, wird die Anlage erneut
durchsucht, damit Woche und Name eines neuen Programms gelesen werden; eine
Änderung, die schon vor dem Senden abgelehnt wurde, sucht nichts. Pausiert der
Cloud-Zugang gerade, folgt die Suche nach dem Ende der Pause, und mehrere
Änderungen in dieser Zeit führen zu einer Suche. Eine gescheiterte Suche wird
nach 5 Minuten wiederholt, dann nach 15 Minuten, einer Stunde und längeren
Wartezeiten.
Unbekannte Zusatzfelder sperren die Bearbeitung und gehen beim unveränderten
Einlesen und Ausgeben nicht verloren. Lesbare Sonderformen bleiben
unverändert anzeigbar; ungültige Formen werden nicht als gültiger Plan gezeigt.

Die Zeiten wiederholen sich in der Ortszeit der Anlage. Ich rechne sie nicht
in UTC um. Auch sonntags gespeicherte 02:30 bleiben bei einer anderen
HA-Zeitzone 02:30. Wie das Gerät während einer Zeitumstellung schaltet,
muss noch praktisch geprüft werden. Ein Tag ohne eigene Schaltpunkte wird
nicht als ausgeschaltete Heizung interpretiert. Urlaubskalender und
Urlaubsdialog bleiben fachlich getrennt. Die Programmansicht zeigt die Woche
zusätzlich als nur lesende Tabelle (Wochenansicht).

Im selben Dialog lässt sich das Warmwasser-Wochenprogramm des Reglers
(`/dhwCircuits/dhw1/programs/pg1/week`, Punkte `{d, t, dhw}`) ändern: als
Entwurf der ganzen Woche, mit Vorher/Nachher, einem PUT der ganzen Woche als
`{"value": [...]}` und Zurücklesen. Die Stufen sind Programmstufen (hoch, aus,
niedrig, eco), keine Temperaturen: Neue Punkte erhalten `high` oder `off`;
`low` und `eco` bleiben nur, wo das Programm sie schon nutzt (ihre Bedeutung
hängt vom Wärmeerzeuger ab). An einem Raumregler mit Wärmepumpe (keine
Hybridanlage) lassen sich neue Warmwasser-Schaltpunkte auch auf Eco und Eco+
setzen, wie in der App (erwartet, ungetestet); der Dialog nennt die Stufen
dann Aus, Eco (`low`), Eco+ (`eco`) und Komfort (`high`). Bei einer
Hybridanlage, einem Kessel oder einer unbekannten Wärmequelle bleiben die
Stufen wie bisher. Gelesene Werte bleiben unverändert (`Off` bleibt `Off`).
Sechs Punkte pro Tag (feste Grenze) und Fünf-Minuten-Zeiten. Seit
0.9.3-beta.7 darf auch ein Warmwassertag ohne Schaltpunkte bleiben, wie bei
den Heizprogrammen: Die ganze Woche wird einmal gesendet und zurückgelesen,
und die Wochenansicht zeigt einen solchen Tag mit der Stufe des Vortags, wie
die App (erwartet, ungetestet). Eine Woche ganz ohne Schaltpunkt wird
weiterhin nicht gesendet.

Das Warmwasserprogramm lässt sich nach einer Rückfrage auf das
Standardprogramm des Reglers zurücksetzen, wie in der App; was das
Standardprogramm enthält, entscheidet der Regler (erwartet, ungetestet). Die
Woche wird vorher frisch gelesen, dann wird einmal `DELETE` auf
`/dhwCircuits/dhw1/programs/pg1/week` gesendet, nie wiederholt, und die Woche
zurückgelesen. Eine geänderte, gültig lesbare Woche bestätigt das
Zurücksetzen; bleibt die Woche gleich, sagt der Dialog, dass es
wahrscheinlich schon das Standardprogramm war. Noch nicht gespeicherte
Änderungen werden verworfen. Geändert wird nur Programm 1. Eine aus der
Heizwoche abgeleitete Warmwasserwoche, wie sie EasyControl und MyMode
anbieten, gibt es nicht; bearbeite die Warmwasserwoche direkt. Hinzufügen und Löschen von
Heizpunkten und das Warmwasserprogramm sind nur mit simulierten Daten
geprüft und an einem echten Regler erwartet, ungetestet.

Vor einem Schreibzugriff prüfe ich die aktuellen Angaben erneut. Beim
Programm vergleiche ich Woche und Tag mit dem angezeigten Stand.
Erkannte Änderungen durch die App stoppen den Vorgang. Jeder Vorgang sendet
jede Anfrage höchstens einmal und liest anschließend zurück. Eine verlorene Antwort
führt zu begrenzten Rückleseversuchen. Anmeldungsausfälle und Anfragelimits
beenden den Vorgang; unbestätigte Werte bleiben bis zur Erholung unverfügbar.
Eine fremde Änderung zwischen letzter Prüfung und PUT lässt sich ohne
dokumentierte atomare Versionsprüfung weiterhin nicht vollständig verhindern.

Diagnose-Schema 20 zeigt Verfügbarkeit und Formateignung ohne Temperaturen,
Zeitpläne, Namen oder zusätzliche Anfragen. Numerische Zonen- und
Programmpfade bleiben erkennbar, unbekannte dynamische IDs redigiert.
Die Prüfungen verwenden synthetische Daten, einen lokalen HTTP-Endpunkt
und native HA-Dialoge. Eine anonymisierte Fixture hält die an einem
TC100.2 beobachtete Lesestruktur fest. Schreibtests am Gerät stehen aus.

### Raumregler der Plattform RRC 2.0

Raumregler wie der CT200 gehören zur selben Plattform wie der TC100.2
(Produkttyp `RRC 2.0`). Ich erkenne sie nur an ihren Ressourcen: Gerätetyp
`rrc2`, Produkttyp `RRC 2.0` oder RRC-Zonen, nie an einem Modellnamen. Ein
Gateway ohne Namen heißt „Raumregler“. Auf einem solchen Regler liest die
Discovery zuerst Zonen-, Programm- und Geräteliste. Vom Gerätebaum liest sie
nur die Geräteliste, je gelistetem Gerät dessen Firmwareversion (höchstens
64 Geräte) und die bekannten Einstellungsblätter seines Typs (eigener Deckel
von 192 Pfaden außerhalb der 512); Geräteschlüssel (`/devices/devN` mit `dlk` und `sgtin`),
`homematicip`, Benutzer-, Installateur-, Passwort-, Standort- und
Telefondaten werden nie abgefragt, gespeichert oder ausgegeben. Eine
HTTP-500-Antwort auf eine Katalog- oder Zusatzabfrage gilt als „fehlt“ und
beendet die Discovery nicht.

Jedes Funkgerät der Liste außer dem Regler selbst wird ein eigenes Gerät
unter dem Raumregler, benannt nach seinem Typ und seiner Listennummer, etwa
„Heizkörperthermostat 2“, mit dem Zonennamen als vorgeschlagenem Bereich.
„Batterie schwach“ ist aktiviert, „Funksignal“ standardmäßig deaktiviert;
beide sind Diagnosewerte. Ventilwerte, Ventilproblem und die Einstellungen
der Funkgeräte (Kindersicherung, Temperatur-Offset, Empfindlichkeit der
Fenster-offen-Erkennung) beschreibt [Raumregler](room-controllers.md#deutsch);
sie sind erwartet, ungetestet. Funkgeräte werden am Regler oder in der App
EasyControl bzw. MyMode angelernt und entfernt: Das Anlernen braucht den
Funkschlüssel des Geräts, den die Integration nie liest.

Für diese Raumregler gibt es keinen lokalen Zugang. Ein Regler mit älterer
Firmware erscheint erst nach dem Firmware-Update und der Einrichtung in der
aktuellen App mit der SingleKey-ID. Funkgeräte und der CT200 sind mit dieser
Integration noch nicht getestet; die Diagnose meldet
`rrc_profile.confirmation: unconfirmed`.

