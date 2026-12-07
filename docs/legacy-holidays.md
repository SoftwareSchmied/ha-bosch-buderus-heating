<!-- site:en -->

# Older holiday formats

I added ICOM holiday periods and the WDDW2 holiday switch to the existing
holiday interface. The formats have separate contracts and write paths.
Physical-device confirmation is still outstanding.

| Format | Reading and interface | Changes |
|---|---|---|
| Modern `/holidayMode/list` | Existing calendar and dialog | Existing collection-based transactions |
| ICOM `/system/holidayModes/hm{id}` | Whole-day calendar events and the existing dialog | Update reported slots; create only in a confirmed free slot; delete with a writable delete resource, on iCom also without one ([see below](#a-km200-with-icom-circuits-after-the-dates-and-deleting-without-a-delete-resource)) |
| WDDW2 `/system/holidayMode` | Holiday switch and a mode-only options dialog | Offered `on` and `off` values with read-back |

## ICOM dates, slots and settings

Slot identifiers come from discovered resources or references. There is no
assumed set of five slots and no guessed circuit assignment. The date string
`2030-10-26/2030-10-28` includes both dates. In the Home Assistant calendar the
event runs from 26 October to the exclusive end on 29 October. The dialog shows
the stored days instead: the end is the last day of the holiday (28 October),
the list of holidays names 26 to 28 October, and a holiday of one day has the
same start and end. Below the last day the dialog shows the length of the
holiday (three days) and the day normal operation returns (29 October). ICOM has no clock fields, quarter-hour requirement or
writable custom holiday name.

On an iCom gateway the dialog picks both dates in one calendar. Days before
today's date on the gateway cannot be chosen and are refused again before
anything is sent; a holiday that has already started keeps its first day.
The days of the gateway's other holidays are marked but can be chosen, since
two holidays may cover different circuits on the same days. The heating
setting appears only when a heating circuit is chosen, the constant
temperature only with a constant-temperature mode, and the hot water setting
only when a hot water circuit is chosen. Hidden fields keep their values.

The unused-slot markers `2009-01-01/2009-01-01`,
`2016-01-01/2016-01-01` and `2017-01-01/2017-01-01` do not become calendar
events. Missing, invalid or unavailable dates do not make a slot free. These
reserved markers cannot be submitted as a new holiday. As in the modern list,
the days lie between 2000 and 2100; the dialog refuses other days with their
own message before anything is sent.

A new holiday takes the first slot, in number order, that is unused or whose
holiday has already ended. A holiday has ended when its last day lies before
today's date on the gateway: the time of Home Assistant plus the last
deviation of the gateway clock (`/gateway/DateTime`), in the holiday time
zone; without a valid gateway clock the date of Home Assistant applies. On
its last day a holiday keeps its slot. The slot is read again right before it
is overwritten; if the app has set a new holiday there meanwhile, nothing is
sent. The ended holiday then disappears from the calendar. When no slot is
free, the dialog still offers a new holiday and says how many holidays the
gateway stores instead of sending anything. Expected, untested on a real
installation.

A new holiday starts with the heating mode `AUTO_SAT` (as on Saturday) and
the hot water mode `OFF` where the slot offers these modes; otherwise the
slot's own modes stay. Both remain changeable in the dialog, and a new
holiday from the calendar uses the same values. Editing a holiday keeps its
modes. Expected, untested.

When an iCom gateway has no holiday yet, the dialog opens the form for a new
holiday directly. The heating mode is taken only when the holiday applies to a
heating circuit, and the fixed temperature only together with a
fixed-temperature mode; the hot water mode is taken only when the holiday
applies to a hot water circuit. Otherwise the slot keeps its values and
nothing is sent for them.

Each slot supplies its own `assignedTo`, `hcMode`, `dhwMode` and optional
`fixTemperature`. Assignment lists and offered modes must be valid.
Every spelling of degrees Celsius (`C`, `°C`, `ºC`, `degC`, `Celsius`) counts
alike, without scaling. Changes require the
resource's write permission, current limits and any advertised step.
The fixed temperature can only be changed with `FIX_TEMP` or
`FIX_TEMPERATURE`. Some gateways offer these modes but report no
`fixTemperature`. In such a slot only these two modes are left out: a new
holiday there starts with `AUTO_SAT` where it is offered, otherwise with
`ECO` (or the first mode offered), and a stored holiday that uses a
fixed-temperature mode stays read-only. Unsupported fields are omitted.
Incomplete contracts remain readable without enabling calendar writes.

One slot becomes one event, even when several circuits report it as active.
Modern and ICOM identifiers remain separate. Equal dates alone do not prove
that two different source formats refer to the same setting, so they are not
silently merged.

Each slot's settings also show as disabled diagnostic sensors named with
the number of the slot: **System – Holiday 2 – Heating** (`hcMode`),
**System – Holiday 2 – Hot water** (`dhwMode`), **System – Holiday 2 –
Constant temperature** (`fixTemperature`) and **System – Holiday 2 –
Delete** (the delete resource), with the entity IDs
`sensor.<device>_system_holiday_2_heating`, `…_holiday_2_hot_water`,
`…_holiday_2_constant_temperature` and `…_holiday_2_delete`. The delete
sensor shows on or off: `TRUE` or `true` (also `1`) is on, `FALSE` or
`false` (also `0`) is off, any other value is unknown.

Up to 0.9.3-beta.6 these sensors had the same name in every slot
(**System – Hc Mode**, **System – Dhw Mode**, **System – Fix Temperature**,
**System – Delete**; the delete sensor showed the raw `true` or `false`), so
Home Assistant numbered their entity IDs (`…_system_hc_mode`,
`…_system_hc_mode_2` …). At the first start after the update, before the
entities are added, I change such an entity ID once to the one of the new
name, as a new installation gives it. Only an entity ID exactly as Home
Assistant made it from the old name moves: the device name (or the name you
gave the device), on Home Assistant 2026.9 and later with the area of the
device in front, then the old name in the language of Home Assistant, as it
is or with Home Assistant's number (`_2`, `_3` …, also when the one before
it is gone). It moves only when the new entity ID is free; settings and
history stay with the entity. Any other entity ID, such as one you set in
Home Assistant, stays, also when it ends like the old one. When two
gateways have the same device name, the same sensor of the gateway whose
entity ID had the lower number takes the new entity ID, whichever gateway
starts first; the other one keeps its entity ID.

## Transactions and recovery

ICOM uses scalar PUT bodies such as `{"value":"OFF"}`. Assignments use the
distinct `{"values":["hc2"]}` body. Deletion sends
`{"value":"TRUE"}` to the selected slot's `delete` resource. These are
synthetic protocol examples, not commands to apply to an installation.
Deletion requires a writable scalar string resource without a unit. If it
advertises allowed values, they must include the documented `TRUE` command.
A slot of an iCom gateway without a delete resource is handled
[below](#a-km200-with-icom-circuits-after-the-dates-and-deleting-without-a-delete-resource).

Before editing, I reread the known resources of the selected slot. Changed
settings are written in this order: hot-water mode, heating mode, fixed
temperature, assignments, and dates last. Unchanged fields are skipped.
Before the first change I check that every field to be changed is
writable, so a read-only field stops the change before anything is sent.
Each change starts right after a complete read of the slot: the initial
one or the read-back of the previous step. After each change I read the slot
again after 0.5 s, and if the value is not yet there, after 1 and 2 s more.
On a gateway that reports the device type `icom`, the read-backs follow after
1, 2, 3 and 4 s.
A lost response to a change is resolved by this read-back, never by sending
it again. A read-back that answers HTTP 404 (not found) for a field of the
slot is read again the same way: a KM200 with iCom answered so for a moment
right after it had accepted a change. If the 404 lasts through every
read-back, the change is reported as not confirmed, like a lasting timeout.
A 404 before the first change still stops it before anything is sent. A change the cloud refuses with a client error (HTTP 400 to 499
except 401, 408, 429 and 499) is reported as refused, with the precondition
hint for HTTP 412, like other changes: it is not read back, nothing else is
sent, and the slot shown stays current. The same holds for a step stopped
before its request was sent (a rate limit, an expired sign-in, no time left
for the request): the slot keeps showing what was read just before it, also
while a rate limit holds the next readings back. If an earlier step of the same change
was already applied, the change is reported as not confirmed instead. An app
change of another field, missing permission, rejected value
or unmatched read-back stops the transaction. No write is retried
automatically and no rollback is attempted. Circuit assignments are compared
as a set and sent in the order the slot advertises them.

A network, authentication or service failure may leave earlier steps applied.
The integration invalidates uncertain readings and ordinary polling restores
them. Successfully reread partial results remain visible. A successful
calendar change is reported only after all requested values match.
PointT has no atomic compare-and-set for this sequence; a concurrent change
inside the remaining request window cannot be ruled out.

## A KM200 with iCom: circuits after the dates and deleting without a delete resource

CHLINDE tested two behaviours of a KM200 with iCom in pull request #149:

- A circuit list sent to a free slot before its dates is answered with
  HTTP 204, but the slot keeps no circuit. Once the dates are set, the
  gateway fills in circuits by itself (two circuits there). Written in the
  order modes, dates, circuits, a new holiday was created and also showed
  in the manufacturer's app.
- The slots have no delete resource (HTTP 403 when they are discovered).
  Setting the dates of a slot to the empty value of a free slot deleted the
  holiday reliably: the gateway cleared its circuits by itself, and the
  holiday disappeared in Home Assistant and in the manufacturer's app, also
  with all five slots taken and after a restart of Home Assistant.

From 0.9.3-beta.7 I handle both as follows. My implementation of these ways
is expected to work like the tested one, untested on a real installation.

**A new holiday.** The order stays: hot water mode, heating mode, fixed
temperature, circuits, dates. Only when the gateway answers the circuits of
a free slot (also one whose holiday has ended) with success, and the
read-back then shows no circuit at all while nothing else changed, the dates
are sent next. Circuits the gateway fills in together with the dates are no
conflict then, as long as the slot offers them and each appears once. If
they differ from the chosen circuits, the circuits are sent once more. Each
request goes out once; a lost answer, an error or other circuits in the
read-back never lead to the dates. Once a gateway has shown this, later new
holidays on it get their dates before the circuits right away, until Home
Assistant restarts. A new holiday in an iCom slot has time for seven steps,
each with its read-back, instead of the five of other holiday changes, so a
slow cloud still leaves time for the dates and the circuits after them.

**A new holiday that is not confirmed.** Only the holiday list of a K30 or
K40 remembers a new holiday that could not be confirmed for ten minutes. In
an iCom slot another attempt takes the next free slot, so the message asks
you to check the holidays in **Manage holiday periods** or in the
manufacturer's app before you try again.

**Stopped between the dates and the circuits.** If the circuits are not
confirmed after the dates (refused, not kept, no answer, a rate limit),
nothing is undone or sent again: the holiday stays with the circuits the
gateway chose, and the dialog or the calendar says that it was saved with its
dates and that its circuits (**Apply to**) need checking. Such an
interruption has not been tested on the gateway (expected, untested).

**Deleting without a delete resource.** Only on an iCom gateway, and only
for a slot whose delete resource answered HTTP 403 or 404 when it was
discovered, the dialog and the calendar offer deleting all the same. The
delete command `TRUE` goes out once, as for any other slot; on a KM200 this
is expected, untested. If the gateway refuses it with a client error, the
dates of the slot are set to the empty value of a free slot of the same
gateway, read just before; only one of the three known empty values is
used. The holiday counts as deleted once dates and circuits read back
empty. A refused delete command is not sent again until Home Assistant
restarts. With every slot taken, the empty value last seen on this gateway
is used: I keep it in a private file per gateway, only for iCom gateways
with such slots, holding nothing but the value and named with a hash
instead of the gateway ID; it is removed with the entry. Without such a
value nothing more is sent, and the dialog explains how to go on. When a
slot that may be free could not be read just then, the message says so
instead of calling every slot taken; another try a few minutes later may
find its empty value. Gateways
with a delete resource delete exactly as before, and so does an HMI800 HP
Light: there deleting stays bound to a delete resource.

The diagnostics of an iCom gateway show these ways under `holiday_writes`
(yes/no and counts, no dates or values), and under `last_write` a trace of
the last holiday change: the field names it planned, sent and saw confirmed,
where it ended and how (see [diagnostics](diagnostics.md#icom-gateways)).

The WDDW2 mode is independent of these slots. It neither creates calendar
events nor accepts holiday dates. Unknown current modes, missing permissions,
or unavailable on/off options block its switch.

## Rules from the component list (expected, untested)

I read the component list `/system/info` and apply two rules to holidays. I
use only the component type (`Id`) and its token (`Tok`) of each entry, never
a serial number, name or version, and the rules only remove choices:

- **HMI800 HP Light (`Id` 240):** with such a controller only the dates of
  a holiday are changed. The dialog shows start and end only (and the delete
  button where the slot allows it); circuits, heating and hot water modes and
  the fixed temperature stay as the slot has them, also when they cannot be
  read or no circuit is assigned. A change sends exactly one PUT of
  `startStop` and reads it back; any other field is refused before the first
  PUT. A new holiday gets its dates only, also in a free slot without
  circuits. The heating circuit's program selection, its comfort and eco
  level controls and the editing of its week programs are not offered there;
  their readings stay, and hot water levels and programs remain (see
  [heating controls](heating-controls.md)).
- **Token 16:** when an entry has token 16, the heating circuits of the
  tokens 24 to 27 (`hc1` to `hc4`) are expected not to be available for a
  holiday. The dialog no longer offers these circuits for a holiday; a circuit
  the slot already has stays.

No system with either case has been observed; both rules are expected,
untested. The diagnostics of an iCom gateway list the `Id`/`Tok` pairs and
whether a rule applies.

## Validation limits

I checked synthetic parser, transaction, HTTP-envelope and Home Assistant
dialog cases. Diagnostics schema 19 reports the detected format without
holiday dates, names, assignments, current modes or temperatures. It adds no
cloud requests. Normal discovery and polling retain their existing bounds.
I have not installed this work on an ICOM or WDDW2 device or performed
physical write tests. Unsupported delete metadata keeps deletion unavailable.

CHLINDE tested pull request #149 on a KM200 with iCom: creating, editing and
deleting holidays, holidays for heating only and for hot water only, and
holidays of one day. From it I took over into 0.9.3 the last holiday day as
the end in the dialog, the repeated read-back after a 404, the slots without
`fixTemperature`, the form that opens directly for an empty calendar and the
modes of circuits not chosen. My port of these parts is expected to work the
same way, untested on a real installation.

In pull request #156 CHLINDE added the shared date-range calendar with the
marked days and the fields for the chosen circuits, and checked the dialog on
a KM200. I took it over into 0.9.3 with one change: the days of another
holiday stay selectable. This change is untested on a real installation.

<!-- site:de -->

## Deutsch

Ich habe ICOM-Urlaubszeiten und den WDDW2-Urlaubsmodus in die vorhandene
Bedienung eingebunden. Die Bestätigung an echten Geräten steht noch aus.

ICOM speichert ganze Urlaubstage in gemeldeten Speicherplätzen. Das
Geräte-Enddatum ist eingeschlossen. Im Kalender von Home Assistant ist das
Enddatum der erste Tag nach dem Urlaub: Aus `2030-10-26/2030-10-28` wird ein
Zeitraum vom 26. bis zum exklusiven Ende am 29. Oktober. Der Dialog zeigt
dagegen die gespeicherten Tage: Ende ist der letzte Urlaubstag (28. Oktober),
die Auswahl nennt den 26. bis 28. Oktober, und ein Urlaub von einem Tag hat
denselben Beginn und dasselbe Ende. Unter dem letzten Tag zeigt der Dialog
die Urlaubsdauer (drei Tage) und den Tag, ab dem wieder Normalbetrieb gilt
(29. Oktober). Uhrzeiten, Viertelstunden und frei
wählbare Urlaubsnamen sind für dieses Format nicht vorgesehen.

Bei einem iCom-Gateway wählt der Dialog beide Tage in einem Kalender. Tage vor
dem heutigen Datum des Gateways lassen sich nicht wählen und werden vor dem
Senden noch einmal abgelehnt; ein schon begonnener Urlaub behält seinen ersten
Tag. Die Tage der anderen Urlaube des Gateways sind markiert, lassen sich aber
wählen, weil zwei Urlaube an denselben Tagen für verschiedene Kreise gelten
können. Die Heizungseinstellung erscheint nur, wenn ein Heizkreis gewählt ist,
die konstante Temperatur nur mit einer Betriebsart mit konstanter Temperatur
und die Warmwassereinstellung nur, wenn ein Warmwasserkreis gewählt ist.
Ausgeblendete Felder behalten ihre Werte.

Ich übernehme Kreise, Betriebsarten, Schreibrechte und Temperaturgrenzen
aus dem jeweiligen Speicherplatz. Die konstante Temperatur nehme ich mit jeder
Schreibweise von Grad Celsius (`C`, `°C`, `ºC`, `degC`, `Celsius`) gleich und
ohne Umrechnung an. Eine fehlende oder fehlerhafte Antwort
gilt nicht als freier Platz. Nur die oben genannten bekannten Leerkennungen
geben einen Platz für das Anlegen frei. Wie in der neuen Urlaubsliste liegen
die Tage zwischen 2000 und 2100; andere Tage lehnt der Dialog mit eigener
Meldung ab, bevor etwas gesendet wird. Die konstante Temperatur lässt sich
nur zusammen mit der entsprechenden Betriebsart ändern. Manche Gateways bieten
diese Betriebsarten an, melden aber kein `fixTemperature`. In einem solchen
Platz lasse ich nur diese beiden Betriebsarten weg: Ein neuer Urlaub beginnt
dort mit `AUTO_SAT`, wenn angeboten, sonst mit `ECO` (oder der ersten
angebotenen Betriebsart), und ein gespeicherter Urlaub mit konstanter
Temperatur bleibt nur lesbar.

Die Löschaktion bleibt als Button im Dialog. Sie erscheint nur, wenn die
zugehörige Löschressource Schreibrechte meldet (bei iCom auch ohne
Löschressource, siehe unten), und öffnet die Bestätigung.
Die Ressource muss das skalare Textformat ohne Einheit liefern. Falls sie
Optionen meldet, muss der Löschbefehl `TRUE` darin enthalten sein.
Es gibt kein zusätzliches Aktionsmenü. WDDW2 erhält einen Ein-/Aus-Schalter
und einen Dialog für diesen Modus, weil das Gerät dort keine Zeiträume
speichert.

Die Einstellungen jedes Speicherplatzes erscheinen außerdem als deaktivierte
Diagnosesensoren mit der Nummer des Platzes im Namen: **Anlage – Urlaubszeit
2 – Heizung** (`hcMode`), **Anlage – Urlaubszeit 2 – Warmwasser**
(`dhwMode`), **Anlage – Urlaubszeit 2 – Konstante Temperatur**
(`fixTemperature`) und **Anlage – Urlaubszeit 2 – Löschen** (die
Löschressource), mit den Entitäts-IDs `sensor.<gerät>_anlage_urlaubszeit_2_heizung`,
`…_urlaubszeit_2_warmwasser`, `…_urlaubszeit_2_konstante_temperatur` und
`…_urlaubszeit_2_loschen`. Der Löschsensor zeigt Ein oder Aus: `TRUE` oder
`true` (auch `1`) ist Ein, `FALSE` oder `false` (auch `0`) ist Aus, jeder
andere Wert ist unbekannt.

Bis 0.9.3-beta.6 hießen diese Sensoren in jedem Platz gleich (**Anlage – Hc
Mode**, **Anlage – Dhw Mode**, **Anlage – Fix Temperature**, **Anlage –
Delete**; der Löschsensor zeigte den Rohwert `true` oder `false`); Home
Assistant hat ihre Entitäts-IDs daher durchnummeriert (`…_anlage_hc_mode`,
`…_anlage_hc_mode_2` …). Beim ersten Start nach dem Update ändere ich eine
solche Entitäts-ID einmal auf die des neuen Namens, wie sie eine
Neuinstallation vergibt, bevor die Entitäten hinzugefügt werden. Es wechselt
nur eine Entitäts-ID, die genau so aussieht, wie Home Assistant sie aus dem
alten Namen gebildet hat: Gerätename (oder der Name, den du dem Gerät gegeben
hast), ab Home Assistant 2026.9 mit dem Bereich des Geräts davor, dann der
alte Name in der Sprache von Home Assistant, so oder mit der Nummer von Home
Assistant (`_2`, `_3` …, auch wenn die davor fehlt). Sie wechselt nur, wenn
die neue Entitäts-ID frei ist; Einstellungen und Verlauf bleiben bei der
Entität. Jede andere Entitäts-ID, etwa eine in Home Assistant selbst gesetzte,
bleibt, auch wenn sie gleich endet. Haben zwei Gateways denselben
Gerätenamen, bekommt derselbe Sensor des Gateways mit der niedrigeren Nummer
die neue Entitäts-ID, egal welches Gateway zuerst startet; der andere behält
seine Entitäts-ID.

Vor dem ersten Schreiben prüfe ich, ob alle zu ändernden Felder schreibbar
sind; ein nicht schreibbares Feld stoppt die Änderung, bevor etwas gesendet
wird. Jedes geänderte ICOM-Feld schreibe ich direkt nach einem vollständigen
Lesen des Speicherplatzes: dem ersten oder dem Zurücklesen des vorigen
Schritts. Danach lese ich den Platz nach 0,5 s erneut, falls der Wert noch
fehlt, nach weiteren 1 und 2 s; bei einem Gateway mit dem Gerätetyp `icom`
nach 1, 2, 3 und 4 s. Eine verlorene Antwort klärt dieses
Zurücklesen, gesendet wird nie ein zweites Mal. Antwortet das Zurücklesen für
ein Feld des Platzes mit HTTP 404 (nicht gefunden), lese ich ebenso erneut:
Ein KM200 mit iCom hat direkt nach einer angenommenen Änderung kurz so
geantwortet. Bleibt der 404 bei jedem Zurücklesen, melde ich die Änderung wie
bei einer andauernden Zeitüberschreitung als nicht bestätigt. Ein 404 vor der
ersten Änderung stoppt sie weiterhin, bevor etwas gesendet wird. Eine Änderung, die die Cloud
mit einem Client-Fehler ablehnt (HTTP 400 bis 499 außer 401, 408, 429 und
499), melde ich wie andere Änderungen als abgelehnt, bei HTTP 412 mit dem
Hinweis auf die fehlende Vorbedingung: Sie wird nicht zurückgelesen, nichts
weiter wird gesendet, und der angezeigte Platz bleibt aktuell. Ebenso bei
einem Schritt, dessen Anfrage gar nicht gesendet wurde (Ratenbegrenzung,
abgelaufene Anmeldung, keine Zeit mehr für die Anfrage): Der Platz zeigt
weiter, was direkt davor gelesen wurde, auch solange eine Ratenbegrenzung die
nächsten Lesungen zurückhält. Wurde ein
früherer Schritt derselben Änderung schon übernommen, melde ich die Änderung
stattdessen als nicht bestätigt. Kreiszuordnungen vergleiche
ich als Menge und sende sie in der gemeldeten Reihenfolge des Platzes. Die
Reihenfolge ist Warmwasser, Heizung, konstante Temperatur, Kreiszuordnung und
zuletzt der Zeitraum. Bei Konflikten oder Fehlern bricht
der Ablauf ab. Bereits ausgeführte Schritte können dabei bestehen bleiben.
Es gibt weder automatische Schreibwiederholungen noch ein eigenmächtiges
Zurücksetzen. Unsichere Anzeigen werden bis zur nächsten erfolgreichen
regulären Abfrage als nicht verfügbar behandelt.

Ich habe die Abläufe mit synthetischen Daten geprüft. Diagnose-Schema 19
nennt die erkannten Formate, enthält aber keine Urlaubszeiten, Namen,
Zuordnungen, aktuellen Betriebsarten oder Temperaturen. Es entstehen dadurch
keine zusätzlichen Cloud-Abfragen. Echte Schreibtests an ICOM- und
WDDW2-Geräten sowie die Bestätigung ihrer jeweiligen Metadaten stehen aus.

Ein neuer Urlaub nimmt den ersten Speicherplatz in Nummernfolge, der leer ist
oder dessen Urlaub bereits vorbei ist. Vorbei ist ein Urlaub, wenn sein
letzter Tag vor dem heutigen Datum des Gateways liegt: Uhrzeit von Home
Assistant plus die letzte Abweichung der Gateway-Uhr (`/gateway/DateTime`),
in der Zeitzone der Urlaube; ohne gültige Gateway-Uhr gilt das Datum von Home
Assistant. Am letzten Tag behält ein Urlaub seinen Platz. Direkt vor dem
Überschreiben lese ich den Platz erneut; hat die App dort inzwischen einen
neuen Urlaub eingetragen, wird nichts gesendet. Der vergangene Urlaub
verschwindet danach aus dem Kalender. Ist kein Platz frei, bietet der Dialog
trotzdem einen neuen Urlaub an und nennt bei der Auswahl, wie viele Urlaube
das Gateway speichert, statt etwas zu senden. Erwartet, an keiner echten
Anlage getestet.

Ein neuer Urlaub beginnt mit der Heizbetriebsart `AUTO_SAT` (wie Samstag) und
der Warmwasser-Betriebsart `OFF`, wenn der Speicherplatz diese anbietet;
sonst bleiben die Betriebsarten des Platzes. Beide bleiben im Dialog
änderbar, ein neuer Urlaub aus dem Kalender nutzt dieselben Werte. Beim
Bearbeiten bleiben die Betriebsarten erhalten. Erwartet, ungetestet.

Hat ein iCom-Gateway noch keinen Urlaub, öffnet der Dialog direkt das
Formular für einen neuen Urlaub. Die Heizbetriebsart übernehme ich nur, wenn
der Urlaub für einen Heizkreis gilt, und die konstante Temperatur nur
zusammen mit einer Betriebsart mit konstanter Temperatur; die
Warmwasser-Betriebsart nur, wenn er für einen Warmwasserkreis gilt. Sonst
behält der Platz seine Werte, und dafür wird nichts gesendet.

CHLINDE hat den Pull Request #149 an einem KM200 mit iCom getestet: Urlaube
anlegen, ändern und löschen, Urlaube nur für die Heizung und nur für das
Warmwasser sowie Urlaube von einem Tag. Daraus habe ich in 0.9.3 übernommen:
den letzten Urlaubstag als Ende im Dialog, das erneute Zurücklesen nach einem
404, Plätze ohne `fixTemperature`, das direkt geöffnete Formular bei leerem
Kalender und die Betriebsarten nicht gewählter Kreise. Meine Übernahme ist
erwartet gleichwertig, an keiner echten Anlage getestet.

Im Pull Request #156 hat CHLINDE den gemeinsamen Kalender für beide Tage mit
den markierten Tagen und die Felder für die gewählten Kreise ergänzt und den
Dialog an einem KM200 geprüft. Ich habe ihn in 0.9.3 mit einer Änderung
übernommen: Die Tage eines anderen Urlaubs bleiben wählbar. Diese Änderung ist
an keiner echten Anlage getestet.

CHLINDE hat außerdem zwei Eigenheiten eines KM200 mit iCom getestet: Eine
Kreisliste, die vor dem Zeitraum an einen freien Platz geht, beantwortet das
Gateway mit HTTP 204, behält aber keinen Kreis; sobald der Zeitraum gesetzt
ist, trägt es selbst Kreise ein (dort zwei). In der Reihenfolge Betriebsarten,
Zeitraum, Kreise entstand der Urlaub und erschien auch in der App des
Herstellers. Die Plätze haben keine Löschressource (HTTP 403 bei der
Erkennung); den Zeitraum eines Platzes auf den Leerwert eines freien Platzes
zu setzen, löschte den Urlaub zuverlässig, auch mit allen fünf Plätzen belegt
und nach einem Neustart von Home Assistant. Ab 0.9.3-beta.7 gehe ich so damit
um; meine Umsetzung ist erwartet gleichwertig, an keiner echten Anlage
getestet:

- **Neuer Urlaub:** Die Reihenfolge bleibt. Nur wenn das Gateway die Kreise
  eines freien Platzes (auch eines mit vergangenem Urlaub) mit Erfolg
  beantwortet und das Zurücklesen danach gar keinen Kreis zeigt, ohne dass
  sich etwas anderes geändert hat, folgt als Nächstes der Zeitraum. Kreise,
  die das Gateway dabei selbst einträgt, gelten dann nicht als Konflikt,
  solange der Platz sie anbietet und jeder nur einmal vorkommt. Weichen sie
  von den gewählten ab, gehen die Kreise noch einmal hinaus. Jede Anfrage
  geht einmal; eine verlorene Antwort, ein Fehler oder andere Kreise führen
  nie zum Zeitraum. Hat ein Gateway das einmal gezeigt, bekommen weitere neue
  Urlaube dort bis zum Neustart von Home Assistant gleich zuerst den
  Zeitraum. Ein neuer Urlaub in einem iCom-Platz hat Zeit für sieben
  Schritte mit je einem Zurücklesen statt der fünf anderer
  Urlaubsänderungen, damit auch bei einer langsamen Cloud Zeit für den
  Zeitraum und die Kreise danach bleibt.
- **Neuer Urlaub nicht bestätigt:** Nur die Urlaubsliste eines K30 oder K40
  merkt sich einen nicht bestätigten neuen Urlaub zehn Minuten lang. In einem
  iCom-Platz belegt ein weiterer Versuch den nächsten freien Platz; die
  Meldung bittet deshalb, die Urlaube unter **Urlaubszeiten verwalten** oder
  in der App des Herstellers zu prüfen, bevor du es erneut versuchst.
- **Abbruch zwischen Zeitraum und Kreisen:** Werden die Kreise danach nicht
  bestätigt (abgelehnt, nicht übernommen, keine Antwort, Ratenbegrenzung),
  wird nichts zurückgenommen oder erneut gesendet. Der Urlaub bleibt mit den
  Kreisen, die das Gateway gewählt hat, und Dialog oder Kalender sagen, dass
  er mit seinem Zeitraum gespeichert ist und seine Kreise (**Anwenden auf**)
  zu prüfen sind. Ein solcher Abbruch ist am Gateway nicht getestet
  (erwartet, ungetestet).
- **Löschen ohne Löschressource:** Nur bei einem iCom-Gateway und nur für
  einen Platz, dessen Löschressource bei der Erkennung HTTP 403 oder 404
  meldete, bieten Dialog und Kalender das Löschen trotzdem an. Der Löschbefehl
  `TRUE` geht einmal hinaus wie bei jedem anderen Platz; an einem KM200 ist
  das erwartet, ungetestet. Lehnt das Gateway ihn mit einem Client-Fehler ab,
  setze ich den Zeitraum des Platzes auf den Leerwert eines freien Platzes
  desselben Gateways, direkt davor gelesen; nur einer der drei bekannten
  Leerwerte wird verwendet. Gelöscht ist der Urlaub, wenn Zeitraum und Kreise
  leer zurückgelesen werden. Einen abgelehnten Löschbefehl sende ich bis zum
  Neustart von Home Assistant nicht erneut. Sind alle Plätze belegt, gilt
  der zuletzt an diesem Gateway gesehene Leerwert: Ich bewahre ihn in einer
  privaten Datei je Gateway auf, nur bei iCom-Gateways mit solchen Plätzen,
  nur mit diesem Wert und mit einem Hash statt der Gateway-ID im Namen; sie
  wird mit dem Eintrag entfernt. Ohne einen solchen Wert sende ich nichts
  weiter, und der Dialog erklärt, wie es weitergeht. Ließ sich ein
  möglicherweise freier Platz gerade nicht lesen, sagt die Meldung das,
  statt alle Plätze als belegt zu nennen; ein neuer Versuch einige Minuten
  später kann seinen Leerwert finden. Gateways mit
  Löschressource löschen genau wie bisher, ebenso ein HMI800 HP Light: Dort
  bleibt das Löschen an eine Löschressource gebunden.

Die Diagnose eines iCom-Gateways zeigt diese Wege unter `holiday_writes`
(ja/nein und Zähler, keine Daten oder Werte) und unter `last_write` eine Spur
der letzten Urlaubsänderung: die Feldnamen, die sie geplant, gesendet und
bestätigt gesehen hat, wo sie endete und wie (siehe
[Diagnose](diagnostics.md#icom-gateways)).

Aus der Komponentenliste `/system/info` lese ich nur Typ (`Id`) und Token
(`Tok`) und wende zwei Regeln an, die nur Auswahl wegnehmen: Bei einem
HMI800 HP Light (`Id` 240) ändere ich bei einem Urlaub nur den Zeitraum. Der
Dialog zeigt nur Beginn und Ende (und das Löschen, wenn der Platz es
erlaubt); Kreise, Betriebsarten und konstante Temperatur bleiben, wie der
Speicherplatz sie hat, auch wenn sie nicht lesbar sind oder kein Kreis
zugeordnet ist. Gesendet wird genau ein PUT von `startStop` mit
Zurücklesen; jede andere Änderung lehnt die Transaktion vor dem ersten
Schreiben ab. Programmauswahl, Temperaturstufen Komfort und Eco und das
Bearbeiten der Wochenprogramme des Heizkreises biete ich dort nicht an; die
Anzeigen bleiben, Warmwasser-Stufen und -Programme ebenfalls. Bei Token 16
biete ich die Heizkreise der Tokens 24 bis 27 nicht neu an. Beide Fälle habe
ich an keiner Anlage gesehen; sie sind erwartet, aber ungetestet.
