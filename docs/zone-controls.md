<!-- site:en -->

# ConnectKey zone controls

I added operating-mode and manual-temperature controls for each reported
ConnectKey zone, separately for heating and cooling. Since 0.9.2 each zone
also has a climate entity that combines mode, target, room temperature and
humidity, and writes the temporary setpoint of the mode `auto` (see
[zone climate](#zone-climate)). The temporary setpoint itself still has no
number entity of its own.

## Zone climate

A zone controller such as an MX400 with radio room thermostats behind a K40
gateway has one climate entity per zone (`<gateway>:zones:zoneN:climate`),
named like the zone. It is created as soon as the zone reports a valid
heating mode, also when the mode is read-only; then it only shows the zone.

| Zone mode | Climate mode | Target |
|---|---|---|
| `off` | Off | none |
| `manual` | Heat (Cool on the cooling side) | `manualRoomSetpoint` of the side |
| `auto` | Auto | the program's `currentRoomSetpoint`; a target set here goes to `temporaryRoomSetpoint` and lasts until the next switch point |

- **Side:** the `heating` leaves normally; the `cooling` leaves while the
  zone's heating circuit reports `currentSuWiMode` `cooling`. Without a
  readable cooling mode the climate stays shown with its room temperature,
  without a mode and without any change (`write_lock` `mode`). A mode that
  is not known or not advertised is shown the same way.
- **Heating circuit of a zone:** taken from the radio devices of the zone
  (`zoneId` and `assignedHC`). Devices naming different circuits, or a
  circuit the installation does not have, leave the zone without one; when
  no device names the zone, an installation with exactly one heating circuit
  uses that one. Without a circuit the zone stays on the heating side only
  while no circuit (and not the global season) reports cooling and every
  season reading is valid. If one reports cooling, or a season reading is
  not valid, the side is unknown: the climate shows the heating side's mode
  with `zone_side` `unknown` and `write_lock` `season`, and sends
  nothing, so a target never lands in the unused heating settings. A zone is
  shown while its mode or its room temperature can be read. The
  zone's own select and number controls of the cooling side still work. The
  diagnostics show this as `circuit_unknown_cooling`.
- **Changes:** right before its one request each change reads the zone's
  mode, the target, and the circuit's `currentSuWiMode` and `controlType`
  again on the gateway; if one of them changed since it was shown, nothing
  is sent. Then the value is read back; a lost answer is resolved by
  reading, never by a second request. A mode with a temperature writes the
  mode first and the target only after the mode is confirmed; the target is
  checked against the new mode before anything is sent.
- **Flags:** a mode or setpoint the zone reports as not available hides the
  climate or its target; one it does not use now (`used` false) refuses the
  change with its own message. The flags are checked again on the reading
  of the change's own request, so a flag reported since the last poll also
  refuses it. A target whose flags follow the mode (a manual setpoint not
  used in the mode auto) is checked after the mode is confirmed, and after a
  new mode the targets are read again a few seconds later. A circuit with the
  control type `constants` is only shown.
- **Clear button:** "Clear temporary setpoint" writes -1 in the mode `auto`
  while a temporary setpoint is active; any
  negative read-back confirms it. When the advertised limits leave -1 out,
  the button is created disabled.
- **Action (calculated):** off in the mode off; otherwise the activity of
  the zone's heating circuit, and heating (cooling) only while the room
  temperature is below (above) the zone's active setpoint, idle otherwise.
  Without the circuit activity, the room temperature or the setpoint it
  stays unknown. The attribute `hvac_action_derived_from` lists the
  readings it combines.
- **Attributes:** `zone_side`, `active_setpoint`, `temporary_override`,
  `child_lock` (read only) and `heating_circuit`.

The select and number controls of the zone (below) stay; since 0.9.2 they
follow the climate's write rules: the setting, the circuit's season and
control type are read again before the request, `used`/`available` of the
current reading decide, and a circuit on constant values sends nothing. The
climate is the simpler way to use a zone. The climate of the heating circuit
the zones belong to also stays: it controls the circuit, the zone climates
control the rooms. On a zone-controlled circuit (`controlType` `ISRC`) the
room setpoints are set per zone.

I tested the climate with automated tests and a synthetic fixture in the
shape of a real report; it is expected, but not yet confirmed on a real
installation.

## Radio room devices

Each radio room device below `/devices/<id>` that reports them gets two
diagnostic entities: **Battery low** (binary sensor, enabled; on for
`BAT_LOW` and `BAT_TOO_LOW`, off for `BAT_NORMAL`; any other state such as
`NO_BAT` or `BAT_FOTA_FORBIDDEN` stays unknown and is shown as
`reported_state` when the device offers it) and **Radio signal** (sensor in dB, disabled by
default). A third diagnostic entity, **RF connection lost since**, is a
timestamp: the controller keeps the placeholder `2000-00-00T00:00` while the
connection was never lost, which is no date, so the sensor shows unknown. A
text with a time zone offset keeps it; a text without one is a local time of
the controller and is read in the Home Assistant time zone. The text as
reported is shown as the attribute `raw_value` (not for the placeholder). The sensor keeps the
identity of the text sensor it replaces. Battery states without an alarm
(`BAT_MEDIUM`, `BAT_FOTA_FORBIDDEN`) and for a device without a battery
(`NO_BAT`, `NOT_BAT`) stay unknown with their `reported_state`.

The radio devices of a ConnectKey controller have no name of their own, so
their entities are named after the zone they belong to (the device's `zoneId`
and the zone's name, or "Zone N" when it has none). A zone with several radio
devices adds "Radio device 1", "Radio device 2" … in the order of the device
numbers. A device without a valid zone keeps the name "Room device N".
Identifiers and entity IDs do not change; a new name shows after a reload.
Room controllers keep their own device entities. Expected, not yet confirmed
on a real installation.

### Setpoint after a mode change

A zone offers only the setpoint of its current mode: `manualRoomSetpoint` in
`manual`, `temporaryRoomSetpoint` in `auto`; the other one is answered with
"not found". After the mode of a zone has changed (in the app or here) I read
the setpoint of the new mode again, a short series of at most three reads, and
poll it from then on. At most three series per setpoint and hour and twelve
in all are started, at least ten minutes apart, and each counts against the
discovery allowance. Nothing is written for this. In `off` there is no
setpoint. The climate shows the program target of `auto` from
`currentRoomSetpoint` while no temporary setpoint exists. A mode together with
a temperature in one call is refused unsent when the target of the new mode is
not known yet; set the mode first, then the temperature.

## Child lock and humidity

The child lock of a zone, `/zones/zone<N>/childLock`, is a text with the two
values `active` and `inactive`. Its reading shows these as **Active** and
**Inactive** in every shipped language (it showed the raw text before). The
lock has exactly two states, so I added a switch: **Child
lock**, a configuration entity that is created **enabled**. It exists only
when the controller reports the path as writable, advertises exactly the
two values `active` and `inactive` and reads one of them; without that path
nothing is created. Turning it on or off follows the write contract of the
other controls: a fresh read, exactly one PUT, a read-back, no retry. This is
a new write function. Confirmed on an MX400 with RT10RF zones (reported by
petergoris-netizen in #131 with 0.9.3-beta.1): the child lock switch and the
handling of the humidity placeholders.

A zone, a radio device or a heating circuit without a humidity sensor can
still report the humidity path, with a value that is no humidity: the error
marker the controller declares for the resource, or a number of zero or
less or above 100 (for example `0`, `-1` or `255`). These values show as unknown, in the
humidity sensors and in the zone climate. A humidity sensor that is first
created while its resource reports such a value is created **disabled**;
sensors that exist already keep their name, entity ID and state of
activation. The diagnostics give the kind of the current reading
(`humidity_reading`), never the value.

## Discovery on large zone controllers

A zone controller with many zones and radio devices used up the discovery
budget of 512 paths before the zone modes and setpoints, because the cloud
refuses many paths on the way. Three rules keep them in and let such a
discovery finish:

- The mode and setpoint leaves of every side a zone directory lists
  (`heating`, `cooling`) are read right after the zone directories, even
  when the side directory itself is refused. Zones without a listed side
  keep them as optional probes; the older names `heat`, `cool` and
  `heatCool` stay optional probes.
- Radio devices that list exactly the same children are the same kind of
  device. A leaf the cloud refuses (HTTP 403) on the first of them is not
  requested for the others (`identical_device_refused` in the diagnostics);
  any other answer requests it for every device. A device that lists other
  children keeps its own requests. Leaves of identical devices wait for the
  first answer for one batch at most.

- Once the 512 shared paths are used up, optional probes and direct reads
  below refused containers go on with an allowance of their own of at most
  400 paths (see [request behavior](request-behavior.md#startup-order-and-time-budgets)).
  In the shape of the report that led to these rules (8 zones, 12 radio
  devices, a refused second heating circuit and three refused heat-source
  entries whose names are not `hsN`) the discovery needs about 700 paths and
  finishes with about 190 of the 400. A directory read from the allowance
  has its children read from it too. The later search for a missing part
  (for example a root that answered 503 at the start) has the same bound.

A still larger installation stops at `resource_limit`; the diagnostics then
name the limit (`resource_limit_scope`).

## Supported commands

The prefix is `/zones/zone{zoneNumber}`. Zone identifiers come from discovery.
The following contracts use the existing PointT gateway resource endpoint.

| Path suffix | Request body | Current requirements |
|---|---|---|
| `/heating/operationMode` | `{"value":"manual"}` | Scalar `stringValue`, writable, known offered mode |
| `/cooling/operationMode` | `{"value":"manual"}` | Same contract, using this cooling resource's options |
| `/heating/manualRoomSetpoint` | `{"value":20.5}` | Scalar `floatValue`, writable, unit `C`, finite bounds |
| `/cooling/manualRoomSetpoint` | `{"value":24}` | Same contract, using this cooling resource's bounds |

The examples are synthetic. They are not defaults or instructions to apply
these temperatures. Only offered `off`, `manual` and `auto` options are
enabled, including valid subsets. Unknown options cannot be written. An
unknown or no longer advertised current mode temporarily blocks the control.

The manual value is stored for manual operation. Changing it does not switch
the zone to manual, change heating/cooling selection or alter another zone.
Selecting a mode sends only that mode command. I require each resource's
current permission and metadata rather than borrowing settings from a
heating circuit or another zone.

The numeric control uses the current `stepSize`, or 0.5 °C when it is
absent. Invalid advertised steps block the control. Since 0.9.2 the step is
a rule of the write: a value between two steps, counted from the minimum, is
refused before anything is sent. Without `stepSize` the step is 0.5 °C.
The zone climate puts
a value converted from °F on the nearest step.
Error markers, invalid samples, compound responses, missing bounds and
unexpected units block writes. The narrow reviewed unit is `C`; no
conversion from an unverified zone wire unit is inferred.

## Confirmation and entity lifecycle

Each transaction sends at most one PUT and then reads the same resource.
A lost PUT response triggers read-back, never an automatic second PUT.
The existing bounded read-back attempts allow a delayed result. Matching
numbers in the wrong zone, wrong unit or an invalid response do not confirm
success. A valid confirmation remains useful if the device simultaneously
removes write permission; the control then becomes unavailable.

Transactions share the coordinator lock. A queued operation rechecks the
latest resource after the preceding confirmation. Authentication and rate
limits follow the existing integration behavior.

Regular polling can add a control when valid metadata arrives later.
Invalid or stale responses disable its operation. A successful update
restores the same entity. New controls have their own `:control` identity
and the name of the value they show and change, such as “Heating: Manual
setpoint”; the reading of the same value says “(state)”. Since 0.9.3-beta.7
these names no longer start with “Set”; since 0.9.3-beta.8 the entity IDs
follow them (see [Entity IDs follow the names](entities.md#entity-ids-follow-the-names)),
unless you set them yourself. Existing reading identities and
default activation remain unchanged. User-defined names and disabled states
are not migrated or overwritten.

Diagnostics schema 18 uses the existing control section to show eligibility,
known options, bounds, UI step and rejection reasons. Since 0.9.2 the
temporary setpoints have a write contract of their own, used only by the
zone climate and its clear button (before: `zone_override_lifecycle_unverified`).
The section `zone_climates` shows per zone whether its climate is shown and
can change the mode and the target, and why not, and under `writes` how many
changes were refused, sent, confirmed by the read-back, unconfirmed or failed
(counts and the last step, no values; the section `zone_setpoint_recovery`
counts the series described above). Diagnostics add no cloud
requests and expose no readings or unknown mode text.

## Boundaries and evidence

Mode and temperature selection each use a single-value PUT. The temporary
setpoint also takes a single float; whether it is active is shown from its
reading (0 or more), not compared with the current switch point, because the
zone's time program is not readable on the known installation.

RRC paths under `/zones/zn{id}`, pairing and weekly programs are outside
these controls; the child lock has its own switch (see
[child lock and humidity](#child-lock-and-humidity)). Identifier selection and polling intervals are
unchanged; for the discovery on large zone controllers (zone sides first, the
allowance of 400 paths beyond the 512) see
[discovery on large zone controllers](#discovery-on-large-zone-controllers).

The [synthetic fixture](../tests/fixtures/contracts/connectkey/zone-controls.json)
describes two zones with different heating/cooling options, bounds and steps.
[Tests](../tests/test_zone_controls.py) cover individual commands, metadata
changes, invalid responses, delayed confirmations, concurrency, recovery
and German/English names and native HA option translations.

Physical-device confirmation is still outstanding. A future permitted test
should compare each reported zone with MyBuderus, record the original mode and
setpoint, verify each selected command in that same zone and restore the
original settings. I made no physical writes for these controls.

The commands, failure cases and recovery are covered by automated tests, with
Ruff, formatting and strict Mypy. These checks do not establish
physical-device compatibility.

<!-- site:de -->

## Deutsch

Ich habe für jede gemeldete ConnectKey-Zone Bedienelemente für Betriebsart und
manuellen Sollwert ergänzt, jeweils getrennt für Heizen und Kühlen. Seit 0.9.2
hat jede Zone außerdem eine Klimaentität, die Betriebsart, Ziel,
Raumtemperatur und Luftfeuchte zusammenfasst und im Automatikbetrieb
(`auto`) den vorübergehenden Sollwert schreibt (siehe
[Zonen-Klima](#zonen-klima)). Der vorübergehende Sollwert selbst hat weiterhin
keine eigene Zahl-Entität.

### Zonen-Klima

Ein Zonenregler wie ein MX400 mit Funk-Raumthermostaten hinter einem
K40-Gateway hat je Zone eine Klimaentität
(`<gateway>:zones:zoneN:climate`), benannt wie die Zone. Sie entsteht, sobald
die Zone eine gültige Heizbetriebsart meldet, auch wenn die Betriebsart nur
lesbar ist; dann zeigt sie die Zone nur an.

| Betriebsart der Zone | Klima-Betriebsart | Ziel |
|---|---|---|
| `off` | Aus | keins |
| `manual` | Heizen (auf der Kühlseite Kühlen) | `manualRoomSetpoint` der Seite |
| `auto` | Automatik | `currentRoomSetpoint` des Programms; ein hier gesetztes Ziel geht an `temporaryRoomSetpoint` und gilt bis zum nächsten Schaltpunkt |

- **Seite:** Normalerweise gelten die Blätter unter `heating`; die Blätter
  unter `cooling` gelten, solange der Heizkreis der Zone `currentSuWiMode`
  `cooling` meldet. Ohne lesbare Betriebsart der Kühlseite bleibt das Klima
  mit seiner Raumtemperatur sichtbar, ohne Betriebsart und ohne jede Änderung
  (`write_lock` `mode`). Eine Betriebsart, die nicht bekannt ist oder nicht
  angeboten wird, wird genauso angezeigt.
- **Heizkreis einer Zone:** Er stammt aus den Funkgeräten der Zone (`zoneId`
  und `assignedHC`). Nennen die Geräte verschiedene Heizkreise oder einen
  Heizkreis, den die Anlage nicht hat, bleibt die Zone ohne Heizkreis; nennt
  kein Gerät die Zone, verwendet eine Anlage mit genau einem Heizkreis diesen.
  Ohne Heizkreis bleibt die Zone nur so lange auf der Heizseite, wie kein
  Heizkreis (und nicht die globale Jahreszeit) Kühlen meldet und jede
  Jahreszeit-Lesung gültig ist. Meldet einer Kühlen oder ist eine
  Jahreszeit-Lesung nicht gültig, ist die Seite unbekannt: Das Klima zeigt
  die Betriebsart der Heizseite mit `zone_side` `unknown` und `write_lock`
  `season` und sendet nichts, damit ein Ziel nie in den ungenutzten
  Heizeinstellungen landet. Eine Zone wird angezeigt, solange sich ihre
  Betriebsart oder ihre Raumtemperatur lesen lässt. Die eigenen Auswahl- und
  Zahl-Bedienelemente der Kühlseite der Zone funktionieren weiterhin. Die
  Diagnose zeigt das als `circuit_unknown_cooling`.
- **Änderungen:** Unmittelbar vor ihrer einen Anfrage liest jede Änderung
  Betriebsart und Ziel der Zone sowie `currentSuWiMode` und `controlType`
  des Heizkreises erneut am Gateway; hat sich einer dieser Werte seit der
  Anzeige geändert, wird nichts gesendet. Danach wird der Wert zurückgelesen;
  eine verlorene Antwort wird durch Lesen geklärt, nie durch eine zweite
  Anfrage. Eine Betriebsart mit Temperatur schreibt zuerst die Betriebsart
  und das Ziel erst, wenn die Betriebsart bestätigt ist; das Ziel wird vor
  dem Senden gegen die neue Betriebsart geprüft.
- **Kennzeichen:** Eine Betriebsart oder ein Sollwert, den die Zone als nicht
  verfügbar meldet, blendet das Klima oder sein Ziel aus; einer, den sie
  gerade nicht nutzt (`used` falsch), lehnt die Änderung mit eigener Meldung
  ab. Die Kennzeichen werden an der Lesung der eigenen Anfrage der Änderung
  erneut geprüft, sodass auch ein seit dem letzten Abruf gemeldetes
  Kennzeichen sie ablehnt. Ein Ziel, dessen Kennzeichen der Betriebsart
  folgen (ein manueller Sollwert, der im Automatikbetrieb nicht genutzt
  wird), wird geprüft, nachdem die Betriebsart bestätigt ist, und nach einer
  neuen Betriebsart werden die Ziele einige Sekunden später erneut gelesen.
  Ein Heizkreis mit der Regelungsart `constants` wird nur angezeigt.
- **Taste zum Aufheben:** **Vorübergehenden Sollwert aufheben** schreibt im
  Automatikbetrieb -1, solange ein vorübergehender Sollwert aktiv ist; jeder
  negative zurückgelesene Wert bestätigt das. Lassen die angebotenen Grenzen
  -1 nicht zu, wird die Taste deaktiviert angelegt.
- **Aktion (berechnet):** In der Betriebsart Aus ist sie aus; sonst folgt sie
  der Aktivität des Heizkreises der Zone, und zwar heizen (kühlen) nur,
  solange die Raumtemperatur unter (über) dem aktiven Sollwert der Zone
  liegt, sonst Leerlauf. Ohne die Aktivität des Heizkreises, die
  Raumtemperatur oder den Sollwert bleibt sie unbekannt. Das Attribut
  `hvac_action_derived_from` nennt die Werte, die sie verbindet.
- **Attribute:** `zone_side`, `active_setpoint`, `temporary_override`,
  `child_lock` (nur lesend) und `heating_circuit`.

Die Auswahl- und Zahl-Bedienelemente der Zone (unten) bleiben; seit 0.9.2
folgen sie den Schreibregeln des Klimas: Die Einstellung sowie Jahreszeit und
Regelungsart des Heizkreises werden vor der Anfrage erneut gelesen,
`used`/`available` der aktuellen Lesung entscheiden, und ein Heizkreis mit
konstanten Werten sendet nichts. Das Klima ist der einfachere Weg, eine Zone
zu bedienen. Auch das Klima des Heizkreises, zu dem die Zonen gehören, bleibt:
Es steuert den Heizkreis, die Zonen-Klimaentitäten steuern die Räume. Auf
einem zonengeregelten Heizkreis (`controlType` `ISRC`) werden die
Raumsollwerte je Zone gesetzt.

Ich habe das Klima mit automatisierten Tests und einer synthetischen Fixture
in der Form einer echten Meldung geprüft; es ist erwartet, an einer echten
Anlage aber noch nicht bestätigt.

### Funk-Raumgeräte

Jedes Funk-Raumgerät unter `/devices/<id>`, das sie meldet, erhält zwei
Diagnose-Entitäten: „Batterie schwach“ (Binärsensor, aktiviert; ein bei
`BAT_LOW` und `BAT_TOO_LOW`, aus bei `BAT_NORMAL`; jeder andere Zustand wie
`NO_BAT` oder `BAT_FOTA_FORBIDDEN` bleibt unbekannt und wird als
`reported_state` gezeigt, wenn das Gerät ihn anbietet) und „Funksignal“
(Sensor in dB, standardmäßig deaktiviert). Eine dritte Diagnose-Entität,
„Funkverbindung unterbrochen seit“, ist ein Zeitstempel: Der Regler behält den
Platzhalter `2000-00-00T00:00`, solange die Verbindung nie unterbrochen war;
das ist kein Datum, deshalb zeigt der Sensor unbekannt. Ein Text mit
Zeitzonen-Versatz behält diesen; ein Text ohne ist eine Ortszeit des Reglers
und wird in der Zeitzone von Home Assistant gelesen. Der Text, wie er gemeldet
wurde, steht im Attribut `raw_value` (nicht beim Platzhalter). Der Sensor
behält die Identität des Textsensors, den er ersetzt. Batteriezustände ohne
Alarm (`BAT_MEDIUM`, `BAT_FOTA_FORBIDDEN`) und die eines Geräts ohne
Batterie (`NO_BAT`, `NOT_BAT`) bleiben unbekannt, mit ihrem
`reported_state`.

Die Funkgeräte eines ConnectKey-Reglers haben keinen eigenen Namen, deshalb
heißen ihre Entitäten nach der Zone, zu der sie gehören (`zoneId` des Geräts
und Name der Zone, oder „Zone N“, wenn sie keinen hat). Hat eine Zone mehrere
Funkgeräte, folgt „Funkgerät 1“, „Funkgerät 2“ … in der Reihenfolge der
Gerätenummern. Ein Gerät ohne gültige Zone behält den Namen „Raumgerät N“.
Kennungen und Entitäts-IDs ändern sich nicht; ein neuer Name zeigt sich nach
dem Neuladen. Raumregler behalten ihre eigenen Geräte-Entitäten. Erwartet, an
einer echten Anlage noch nicht bestätigt.

#### Sollwert nach einem Betriebsartwechsel

Eine Zone bietet nur den Sollwert ihrer aktuellen Betriebsart an:
`manualRoomSetpoint` in `manual`, `temporaryRoomSetpoint` in `auto`; der
andere wird mit „nicht gefunden“ beantwortet. Hat sich die Betriebsart einer
Zone geändert (in der App oder hier), lese ich den Sollwert der neuen
Betriebsart erneut, in einer kurzen Folge von höchstens drei Lesungen, und
frage ihn ab dann regelmäßig ab. Je Sollwert und Stunde starten höchstens
drei solche Folgen und insgesamt höchstens zwölf, mit mindestens zehn Minuten
Abstand, und jede zählt gegen das Discovery-Kontingent. Dafür wird nichts
geschrieben. In `off` gibt es keinen Sollwert. Solange kein vorübergehender
Sollwert existiert, zeigt das Klima im Automatikbetrieb das Programmziel aus
`currentRoomSetpoint`. Eine Betriebsart zusammen mit einer Temperatur in
einem Aufruf wird ungesendet abgelehnt, wenn das Ziel der neuen Betriebsart
noch nicht bekannt ist; wähle dann zuerst die Betriebsart und danach die
Temperatur.

### Kindersicherung und Luftfeuchte

Die Kindersicherung einer Zone, `/zones/zone<N>/childLock`, ist ein Text mit
den beiden Werten `active` und `inactive`. Ihre Lesung zeigt sie in allen
ausgelieferten Sprachen als **Aktiv** und **Inaktiv** (vorher stand der
Rohtext da). Die Sperre kennt genau zwei Zustände, deshalb habe ich einen
Schalter ergänzt: **Kindersicherung**, eine Konfigurations-Entität, die
**aktiviert** angelegt wird. Er existiert nur, wenn der Regler den Pfad als
schreibbar meldet, genau die beiden Werte `active` und `inactive` anbietet
und einen davon liest; ohne diesen Pfad entsteht nichts. Ein- und Ausschalten
folgt dem Schreibvertrag der anderen Bedienelemente: frisch lesen, genau ein
PUT, Rücklesen, keine Wiederholung. Das ist eine neue Schreibfunktion.
Bestätigt auf einem MX400 mit RT10RF-Zonen (gemeldet von petergoris-netizen
in #131 mit 0.9.3-beta.1): der Schalter der Kindersicherung und die Behandlung
der Feuchte-Platzhalter.

Eine Zone, ein Funkgerät oder ein Heizkreis ohne Feuchtefühler kann den
Feuchtepfad trotzdem melden, mit einem Wert, der keine Feuchte ist: dem
Fehlerwert, den der Regler für die Ressource angibt, oder einer Zahl von null
oder kleiner oder über 100 (zum Beispiel `0`, `-1` oder `255`). Solche
Werte zeigen unbekannt, in den Feuchtesensoren und im Zonen-Klima. Ein
Feuchtesensor, der erstmals angelegt wird, während seine Ressource einen
solchen Wert meldet, wird **deaktiviert** angelegt; bereits vorhandene
Sensoren behalten Namen, Entitäts-ID und Aktivierungszustand. Die Diagnose
nennt die Art der aktuellen Lesung (`humidity_reading`), nie den Wert.

### Discovery auf großen Zonenreglern

Ein Zonenregler mit vielen Zonen und Funkgeräten verbrauchte das
Discovery-Budget von 512 Pfaden, bevor die Betriebsarten und Sollwerte der
Zonen an der Reihe waren, weil die Cloud unterwegs viele Pfade verweigert.
Drei Regeln halten sie im Budget und lassen eine solche Discovery
abschließen:

- Die Blätter für Betriebsart und Sollwerte jeder Seite, die ein
  Zonenverzeichnis auflistet (`heating`, `cooling`), werden direkt nach den
  Zonenverzeichnissen gelesen, auch wenn das Verzeichnis der Seite selbst
  verweigert wird. Zonen ohne aufgelistete Seite behalten sie als optionale
  Proben; die älteren Namen `heat`, `cool` und `heatCool` bleiben
  optionale Proben.
- Funkgeräte, die genau dieselben Unterpunkte auflisten, sind dieselbe Art
  Gerät. Ein Blatt, das die Cloud beim ersten von ihnen verweigert (HTTP 403),
  wird bei den anderen nicht abgefragt (`identical_device_refused` in der
  Diagnose); jede andere Antwort fragt es bei jedem Gerät ab. Ein Gerät, das
  andere Unterpunkte auflistet, behält seine eigenen Anfragen. Blätter
  gleichartiger Geräte warten höchstens einen Batch lang auf die erste
  Antwort.

- Sind die 512 gemeinsamen Pfade verbraucht, lesen optionale Proben und
  direkte Lesungen unter verweigerten Verzeichnissen mit einem eigenen
  Kontingent von höchstens 400 Pfaden weiter (siehe
  [Anfrageverhalten](request-behavior.md#startup-order-and-time-budgets)).
  In der Form der Meldung, die zu diesen Regeln führte (8 Zonen,
  12 Funkgeräte, ein verweigerter zweiter Heizkreis und drei verweigerte
  Wärmeerzeuger-Einträge, deren Namen nicht `hsN` sind), braucht die
  Discovery etwa 700 Pfade und schließt mit etwa 190 der 400 ab. Bei einem
  Verzeichnis, das aus dem Kontingent gelesen wird, werden auch seine
  Unterpunkte daraus gelesen. Die spätere Suche nach einem fehlenden Teil
  (zum Beispiel einem Wurzelpfad, der beim Start mit 503 antwortete) hat
  dieselbe Grenze.

Eine noch größere Anlage endet bei `resource_limit`; die Diagnose nennt dann
die Grenze (`resource_limit_scope`).

### Unterstützte Befehle

Das Präfix ist `/zones/zone{zoneNumber}`. Die Zonenkennungen stammen aus der
Discovery. Die folgenden Verträge verwenden den vorhandenen
Ressourcen-Endpunkt des PointT-Gateways.

| Pfadendung | Anfrageinhalt | Aktuelle Voraussetzungen |
|---|---|---|
| `/heating/operationMode` | `{"value":"manual"}` | Skalarer `stringValue`, schreibbar, bekannte angebotene Betriebsart |
| `/cooling/operationMode` | `{"value":"manual"}` | Gleicher Vertrag, mit den Optionen dieser Kühl-Ressource |
| `/heating/manualRoomSetpoint` | `{"value":20.5}` | Skalarer `floatValue`, schreibbar, Einheit `C`, endliche Grenzen |
| `/cooling/manualRoomSetpoint` | `{"value":24}` | Gleicher Vertrag, mit den Grenzen dieser Kühl-Ressource |

Die Beispiele sind synthetisch. Sie sind keine Vorgaben und keine
Aufforderung, diese Temperaturen einzustellen. Nur angebotene Optionen
`off`, `manual` und `auto` werden freigegeben, auch gültige Teilmengen.
Unbekannte Optionen lassen sich nicht schreiben. Eine unbekannte oder nicht
mehr angebotene aktuelle Betriebsart sperrt das Bedienelement vorübergehend.

Der manuelle Wert wird für den manuellen Betrieb gespeichert. Ihn zu ändern
schaltet die Zone nicht auf manuell, ändert nicht die Wahl zwischen Heizen
und Kühlen und wirkt nicht auf eine andere Zone. Die Wahl einer Betriebsart
sendet nur diesen einen Befehl. Ich verlange die aktuelle Berechtigung und
die Metadaten jeder einzelnen Ressource, statt Einstellungen von einem
Heizkreis oder einer anderen Zone zu übernehmen.

Das Zahl-Bedienelement verwendet die aktuelle `stepSize`, ohne diese Angabe
0,5 °C. Ungültige angebotene Schrittweiten sperren das Bedienelement. Seit
0.9.2 ist die Schrittweite eine Regel des Schreibens: Ein Wert zwischen zwei
Schritten, gezählt ab dem Minimum, wird abgelehnt, bevor etwas gesendet wird.
Ohne `stepSize` beträgt die Schrittweite 0,5 °C. Die Zonen-Klimaentität legt
einen aus °F umgerechneten Wert auf den nächsten Schritt. Fehlermarker,
ungültige Lesungen, zusammengesetzte Antworten, fehlende Grenzen und
unerwartete Einheiten sperren das Schreiben. Die eng geprüfte Einheit ist
`C`; eine Umrechnung aus einer nicht geprüften Einheit der Zone wird nicht
abgeleitet.

### Bestätigung und Lebenszyklus der Entitäten

Jeder Vorgang sendet höchstens einen PUT und liest danach dieselbe Ressource.
Eine verlorene PUT-Antwort löst ein Rücklesen aus, nie automatisch einen
zweiten PUT. Die vorhandenen, begrenzten Rückleseversuche lassen ein
verzögertes Ergebnis zu. Passende Zahlen in der falschen Zone, eine falsche
Einheit oder eine ungültige Antwort bestätigen keinen Erfolg. Eine gültige
Bestätigung bleibt brauchbar, wenn das Gerät gleichzeitig die
Schreibberechtigung entzieht; das Bedienelement wird dann nicht verfügbar.

Die Vorgänge teilen sich die Sperre des Koordinators. Ein wartender Vorgang
prüft nach der vorhergehenden Bestätigung erneut die neueste Ressource.
Anmeldung und Anfragelimits folgen dem vorhandenen Verhalten der Integration.

Das reguläre Abfragen kann ein Bedienelement hinzufügen, wenn gültige
Metadaten später eintreffen. Ungültige oder veraltete Antworten sperren seine
Bedienung. Eine erfolgreiche Aktualisierung stellt dieselbe Entität wieder
her. Neue Bedienelemente haben eine eigene `:control`-Identität und den
Namen des Werts, den sie anzeigen und ändern, etwa „Heizen: Manueller
Sollwert“; die Lesung desselben Werts trägt „(Status)“. Seit 0.9.3-beta.7
enthalten diese Namen kein „einstellen“ mehr; seit 0.9.3-beta.8 folgen
ihnen die Entitäts-IDs (siehe
[Entitäts-IDs folgen den Namen](entities.md#entity-ids-follow-the-names)),
außer du hast sie selbst gesetzt. Bestehende Identitäten der Lesungen und die
Standardaktivierung bleiben unverändert. Selbst vergebene Namen und
deaktivierte Zustände werden nicht migriert oder überschrieben.

Diagnose-Schema 18 verwendet den vorhandenen Abschnitt für Bedienelemente,
um Eignung, bekannte Optionen, Grenzen, Schrittweite der Oberfläche und
Ablehnungsgründe zu zeigen. Seit 0.9.2 haben die vorübergehenden Sollwerte
einen eigenen Schreibvertrag, den nur das Zonen-Klima und seine Taste zum
Aufheben verwenden (vorher: `zone_override_lifecycle_unverified`). Der
Abschnitt `zone_climates` zeigt je Zone, ob ihr Klima angezeigt wird und
Betriebsart und Ziel ändern kann, und warum nicht, und unter `writes`, wie
viele Änderungen abgelehnt, gesendet, durch das Rücklesen bestätigt,
unbestätigt geblieben oder fehlgeschlagen sind (Zähler und der letzte Schritt,
keine Werte; der Abschnitt `zone_setpoint_recovery` zählt die oben
beschriebenen Folgen). Die Diagnose stellt keine zusätzlichen Cloud-Anfragen
und gibt keine Messwerte und keine unbekannten Betriebsart-Texte preis.

### Grenzen und Nachweise

Betriebsart und Temperatur werden jeweils mit einem PUT eines einzelnen Werts
gewählt. Auch der vorübergehende Sollwert nimmt eine einzelne Gleitkommazahl;
ob er aktiv ist, zeigt seine Lesung (0 oder mehr), nicht ein Vergleich mit dem
aktuellen Schaltpunkt, weil sich das Zeitprogramm der Zone an der bekannten
Anlage nicht lesen lässt.

RRC-Pfade unter `/zones/zn{id}`, Kopplung und Wochenprogramme gehören nicht
zu diesen Bedienelementen; die Kindersicherung hat ihren eigenen Schalter
(siehe [Kindersicherung und Luftfeuchte](#kindersicherung-und-luftfeuchte)). Die Auswahl der
Kennungen und die Abfrageintervalle bleiben unverändert; zur Discovery auf
großen Zonenreglern (Zonenseiten zuerst, Kontingent von 400 Pfaden über die
512 hinaus) siehe
[Discovery auf großen Zonenreglern](#discovery-auf-großen-zonenreglern).

Die [synthetische Fixture](../tests/fixtures/contracts/connectkey/zone-controls.json)
beschreibt zwei Zonen mit unterschiedlichen Optionen für Heizen und Kühlen,
Grenzen und Schrittweiten. Die [Tests](../tests/test_zone_controls.py) decken
einzelne Befehle, Änderungen der Metadaten, ungültige Antworten, verzögerte
Bestätigungen, Gleichzeitigkeit, Erholung sowie deutsche und englische Namen
und die nativen Übersetzungen der Optionen in Home Assistant ab.

Die Bestätigung an einem echten Gerät steht noch aus. Ein künftiger, erlaubter
Test sollte jede gemeldete Zone mit MyBuderus vergleichen, Betriebsart und
Sollwert vorher festhalten, jeden gewählten Befehl in derselben Zone prüfen
und danach die ursprünglichen Einstellungen wiederherstellen. Ich habe für
diese Bedienelemente nichts an einem echten Gerät geschrieben.

Befehle, Fehlerfälle und Erholung sind mit automatisierten Tests geprüft,
dazu Ruff, Formatprüfung und striktes Mypy. Diese Prüfungen belegen keine
Kompatibilität mit echten Geräten.
