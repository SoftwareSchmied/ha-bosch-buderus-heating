# Water softeners / Wasserenthärter

<!-- site:de -->

## Deutsch

Die Integration unterstützt den Buderus Logawater Soft WE800i aus
[Issue #60](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/60).
Ein Besitzer hat an einem WE800i (WX100, Firmware 01.00.00) die Werte
bestätigt: Salzfüllstand, verfügbares Weichwasser, Wasserdurchfluss,
Regenerationszustand, Zeit bis zur nächsten Regeneration, Salzvorrat niedrig
mit der Ersatzschwelle von 20 Prozent und den Zustand des Urlaubsmodus (siehe
[bestätigte Installationen](confirmed-installations.de.md#weitere-geräte)).
Die Bedienelemente wurden dort nicht getestet.

### Erkennung und Anzeigen

Ein ausdrücklich erkanntes Enthärtermodell erhält die dokumentierten
Abfragen unter `/swCircuits/sw1`. Die Hardwarekennung WX100 allein reicht
dafür nicht aus. Weitere Kreise kommen ausschließlich aus gemeldeten
Referenzen. Deren Pfade haben Vorrang vor ergänzenden Abfragen. Die bekannten
Blattressourcen werden auch bei einem unlesbaren übergeordneten Verzeichnis
geprüft. Die Grenzen von 30 Pfaden je Batch, 512 Pfaden und acht Ebenen gelten
weiterhin, ebenso die gemeinsame Abfrage und die Cloud-Sperrzeiten.

Alle Entitäten bleiben unter dem vorhandenen Gateway-Gerät. Es entsteht kein
zusätzliches Gerät pro Enthärterkreis. Bestehende Heizungsentitäten und ihre
Kennungen werden nicht umbenannt.

| Pfad unter `/swCircuits/{sw}/` | Anzeige | Einheit und Bedeutung |
|---|---|---|
| `sensor/saltLevel` | Salzfüllstand | Prozent; ein Wert unter 0 oder über 100 wird wie gesendet gezeigt |
| `sensor/saltLevelAlarm` | Salz-Warnschwelle | Prozent; ein Wert unter 0 oder über 100 wird wie gesendet gezeigt |
| beide Salzressourcen | Salzvorrat niedrig | Füllstand kleiner oder gleich der gemeldeten Schwelle; ohne Schwellenressource 20 Prozent |
| `sensor/availableWater` | Verfügbares Weichwasser | Liter oder gemeldete Kubikmeter; Vorrat, kein Verbrauchszähler |
| `sensor/waterFlow` | Wasserdurchfluss | Liter pro Minute |
| `regeneration/enabled` | Regeneration aktiv | Nur `on` und `off` werden zu einem Binärzustand |
| `regeneration/phase` | Regenerationsphase | Sieben bekannte Phasen, deutsch und englisch übersetzt |
| `regeneration/totalProgressStatus` | Regenerationsfortschritt | Prozent; ein Wert unter 0 oder über 100 wird wie gesendet gezeigt |
| `regeneration/totalRemainingTime` | Verbleibende Regenerationszeit | Gemeldete Zeiteinheit; ohne Einheit Sekunden |
| `regeneration/timeUntilNext` | Zeit bis zur nächsten Regeneration | Gemeldete Zeiteinheit; ohne Einheit Tage |
| `regeneration/singleRegAppoint` | Geplante Regeneration | Gemeldete Zeiteinheit; ohne Einheit Tage |
| `holidayMode/enabled` | Urlaubsmodus | Eigener Zustand des Enthärters |
| `/system/appliance/model` | Kapazität (Diagnose, deaktiviert) | Liter aus dem Modellnamen: die Ziffern nach einem bekannten Typnamen (8000iS, WE800i, 4000S, WE400, 5000S, WE500), zum Beispiel 18 L bei „WE800i 18“; ohne solche Ziffern kein Wert |

Fehlt bei Salzfüllstand, Schwelle, Fortschritt, Wasservorrat oder Durchfluss
die Einheit, verwende ich die jeweilige oben genannte Zuordnung. Eine andere
ausdrücklich gemeldete Einheit zeige ich mit dem Wert, aber ohne Einheit und
Geräteklasse; ein Bedienelement braucht weiter eine bekannte Einheit. Ein Wert
unter 0 oder über dem üblichen Höchstwert wird wie gesendet gezeigt und einmal
je Pfad im Protokoll (Stufe Info) vermerkt, ohne den Wert selbst. Fehlende,
ungültige und nicht endliche Werte sowie vom Gerät als Fehlerwert deklarierte
Werte ergeben keinen erfundenen Nullwert. Eine ausgefallene Quelle wird nicht
durch eine andere ersetzt.

Die Salzwarnung verwendet die Ganzzahlanteile von Füllstand und
Schwelle desselben Kreises nach deren Float-Interpretation. Bei 20,9 Prozent
Füllstand und 20 Prozent Schwelle ist sie deshalb bereits aktiv. Fehlt die
Schwellenressource, verwende ich den Ersatzwert von 20 Prozent. Eine
bekannte, aber ungültige, ausgefallene oder veraltete Quelle bleibt unbekannt.
Der gemessene Füllstand behält seine Nachkommastellen. W006 bleibt ohne
zusätzliche Bedeutungszuordnung.
Der separate Code E7 ist kein Beleg für die Bedeutung von W006 und ersetzt
nicht die numerische Salzwarnung.

Meldungen eines Wasserenthärters mit den Anzeigecodes E1 bis E10 erhalten
eine kurze, eigenständig formulierte Beschreibung,
etwa „Salzstand niedrig, bald Salz nachfüllen“ für E7; der Link zur
Fehlercode-Suche bleibt daneben erhalten. Erwartet, an keiner echten Anlage
getestet. Andere Codes wie W006 bleiben ohne Beschreibung.

### Regenerationsphasen

Ich vereinheitliche die Groß-/Kleinschreibung der sieben bekannten Codes
`normal`, `refill`, `brine_preparation`, `brine_draw`, `backwash`, `rinse` und
`end`. Beispielsweise werden `BACKWASH` und `Backwash` als `backwash` erkannt
und weiterhin als „Rückspülen“ angezeigt. Die vorhandenen Enum-Schlüssel,
Übersetzungen und Entitäts-IDs bleiben erhalten.

Die Toleranz gilt ausschließlich für die Schreibweise dieser ASCII-Codes und
erst nach der Prüfung der skalaren Datenform. Zusätzliche Leerzeichen, andere
Trennzeichen und unbekannte Texte werden nicht zu einer Phase umgedeutet.
Fehlende Werte, Objekte, Listen und Referenzen bleiben ungültig. Eine später
wieder gültige Antwort aktualisiert dieselbe Entität im regulären Polling.
Die ursprüngliche API-Antwort bleibt unverändert. Für `on`/`off`-Zustände und
Schreibbefehle gilt weiterhin die bisherige Prüfung.

Eine andere Schreibweise wurde mit synthetischen Antworten nachgestellt; in
Issue #60 ist sie bislang nicht als tatsächliche Geräteantwort belegt. Die
Vorbereitung für den Praxistest steht in der
[WE800i-Prüfanleitung](water-softener-validation.md).

### Bedienelemente

Salz-Warnschwelle und Urlaubsmodus sind standardmäßig aktiviert; die übrigen
Bedienelemente (Regeneration planen, Regeneration starten) bleiben standardmäßig
deaktiviert. Die Bestätigung an einem echten Gerät steht noch aus. Sie
erscheinen nur bei passenden aktuellen Schreibrechten, Optionen und Grenzen.

| Bedienelement | Verhalten |
|---|---|
| Salz-Warnschwelle | Zahlenfeld mit den angebotenen Grenzen innerhalb von 0 bis 100 Prozent |
| Urlaubsmodus | Schalter für die angebotenen Codes `on` und `off` |
| Regeneration planen | Zahlenfeld in Tagen; Grenzen stammen vom Gerät, ohne gemeldete Grenzen 1 bis 15 Tage |
| Regeneration starten | Eigene Taste für den belegten Befehl `on` |

Die Salz-Warnschwelle und die Tage bis zur geplanten Regeneration nehmen nur
ganze Zahlen an; ein Wert mit Nachkommastellen wird vor dem
Senden abgewiesen. Die Grenzen stammen weiter vom Gerät. Alle Schreibzugriffe
verwenden die vorhandene gemeinsame Prüfung, Serialisierung und
Rücklesebestätigung. Ein Timeout führt zu keinem zweiten Startbefehl. Den
Start und die geplante Regeneration lese ich nach 2, 4 und 8 Sekunden zurück
(insgesamt 14 Sekunden), damit eine langsamere Bestätigung
nicht als „nicht bestätigt“ gemeldet wird; nach einer bestätigten geplanten
Regeneration wird die Zeit bis zur nächsten Regeneration (falls vorhanden) etwa
fünf Sekunden später einmal neu gelesen. Die Taste *Regeneration starten*
sendet den Befehl bei jedem Druck, auch wenn der Enthärter noch „läuft“
meldet, und liest ihn danach zurück. Die übrigen Bedienelemente senden für
einen Wert, den das Gerät schon meldet, nichts. Erwartet,
an keiner echten Anlage getestet. Eine Abbruchtaste für die Regeneration ist
nicht freigegeben, weil ein angebotener Code `off` allein keinen bestätigten
Abbruchablauf belegt.

Ich prüfe für Anzeigen und Bedienelemente dieselbe skalare Datenform.
Referenzen, Wertelisten oder Objekte sperren die betreffenden Bedienelemente
und ihre Schreibzugriffe auch dann, wenn Schreibrechte und Grenzen passen.
Nach einer wieder gültigen Antwort werden dieselben Entitäten wieder bedienbar.

### Diagnose und noch nötige Bestätigung

Die Diagnose enthält die Angaben zum erkannten Geräteprofil und zu den
zusätzlichen Abfragen. Pro Enthärterressource zeigt sie Schemafehler, Einheit
und die Gültigkeit des Wertes, aber keinen Messwert, unbekannten Zustandstext
oder Zugangsdaten. Zusätzlich unterscheide ich registrierte, deaktivierte, nicht
geladene, unbekannte und nicht verfügbare Entitäten. Namen und Entitäts-IDs
werden nicht exportiert. Unbekannte dynamische Kreiskennungen werden redigiert.
Der Export verursacht keine zusätzlichen Cloud-Anfragen.

Noch offen sind Prüfungen bei Unterbrechung und Wiederherstellung der
Verbindung und die Schreibtests. Schreibtests sollen einzeln erfolgen, mit
dokumentierter Einstellung, Ergebnis in MyBuderus und gegebenenfalls
wiederhergestelltem Ausgangswert. Eine manuell gestartete Regeneration ist ein realer Geräteablauf.

### Verbrauch und letzte Regeneration

Der Weichwasserverbrauch stammt aus der Aufzeichnung
`/recordings/swCircuits/sw1/sensor/water` (nur Cloud). Ich lese sie nur bei
einer Anlage mit Enthärterkreis und lege fünf Zeitraum-Entitäten an (gestern,
aktueller und vorheriger Monat, aktuelles und vorheriges Jahr, Benennung
*Wasserverbrauch … (Anlagenaufzeichnung)*). Sie sind standardmäßig
deaktiviert und rein lesend. Antwortet der Pfad nicht oder in einer anderen
Einheit als Liter oder Kubikmeter, entsteht keine Entität. Ich berechne
keinen Gesamtverbrauch aus einzelnen Durchflussmessungen. Aufbau, Import in die
Statistik und Grenzen: [Aufzeichnungen](recordings.md).

Die Entität *Letzte Regeneration (berechnet)* (Zeitstempel, deaktiviert,
rein lesend) merkt sich den Zeitpunkt, zu dem `regeneration/enabled` von „läuft“
auf „läuft nicht“ wechselt, und behält ihn über Neustarts. Die Genauigkeit
entspricht dem Abfrageintervall. Eine Regeneration, die während eines
Home-Assistant-Stopps oder zwischen zwei Abfragen beginnt und endet, wird nicht
bemerkt.

Zusätzlich lese ich das Regenerationsprotokoll des Enthärters
(`/swCircuits/sw1/regeneration/log`, mit den langsamen Abfragen) als optionalen
Pfad. Antwortet er, zeigt die Entität *Letzte Regeneration* (Zeitstempel,
deaktiviert) den jüngsten Eintrag; die letzten Regenerationen (höchstens 31,
neueste zuerst) stehen im Attribut `regenerations`, das nicht in den Verlauf
geschrieben wird. Ein Eintrag ist ein Datum oder ein Datum mit Uhrzeit, mit oder
ohne Zeitzone. Eine Uhrzeit ohne Zeitzone lese ich in der Zeitzone des Gateways
(`/gateway/tzInfo/timeZone`), sonst in der von Home Assistant; diese Annahme
beruht nur auf Vorführdaten. Einträge mehr als einen Tag in der Zukunft und
unlesbare Einträge verwerfe ich; ohne brauchbaren Eintrag ist der Zustand
unbekannt. Antwortet der Pfad nicht, entsteht keine Entität. Die berechnete
Entität bleibt als Rückfall. Die Diagnose zeigt nur die Form des Protokolls
(Anzahl, Art der Einträge, verworfene Einträge), keine Zeitpunkte.

Beides ist erwartet, aber an keinem echten Enthärter getestet. Über
Rückmeldungen auf GitHub freue ich mich.

<!-- site:en -->

## English

The integration supports the Buderus Logawater Soft WE800i from
[issue #60](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/60).
An owner confirmed the readings on a WE800i (WX100, firmware 01.00.00): salt
level, available soft water, water flow, regeneration state, time until the
next regeneration, low salt with the fallback threshold of 20 percent, and the
holiday mode state (see
[confirmed installations](confirmed-installations.md#additional-devices)).
The controls were not tested there.

### Detection and readings

An explicitly recognised softener model gets the documented probes below
`/swCircuits/sw1`. The hardware ID WX100 alone is not enough for this.
Further circuits come only from advertised references. Their paths take
priority over supplementary probes. The known leaf resources are checked even
when a parent directory cannot be read. The limits of 30 paths per batch, 512
paths and eight levels still apply, as do the shared polling and the cloud
pauses.

All entities stay below the existing gateway device. No extra device is
created per softener circuit. Existing heating entities and their IDs are not
renamed.

| Path below `/swCircuits/{sw}/` | Reading | Unit and meaning |
|---|---|---|
| `sensor/saltLevel` | Salt level | Percent; a value below 0 or above 100 is shown as sent |
| `sensor/saltLevelAlarm` | Salt warning threshold | Percent; a value below 0 or above 100 is shown as sent |
| both salt resources | Low salt | Level at or below the reported threshold; without a threshold resource 20 percent |
| `sensor/availableWater` | Available soft water | Litres or reported cubic metres; a stored volume, not a consumption counter |
| `sensor/waterFlow` | Water flow | Litres per minute |
| `regeneration/enabled` | Regeneration active | Only `on` and `off` become a binary state |
| `regeneration/phase` | Regeneration phase | Seven known phases, translated into German and English |
| `regeneration/totalProgressStatus` | Regeneration progress | Percent; a value below 0 or above 100 is shown as sent |
| `regeneration/totalRemainingTime` | Remaining regeneration time | Reported time unit; without a unit seconds |
| `regeneration/timeUntilNext` | Time until next regeneration | Reported time unit; without a unit days |
| `regeneration/singleRegAppoint` | Planned regeneration | Reported time unit; without a unit days |
| `holidayMode/enabled` | Holiday mode | The softener's own state |
| `/system/appliance/model` | Capacity (diagnostic, disabled) | Litres from the model name: the digits after a known type name (8000iS, WE800i, 4000S, WE400, 5000S, WE500), for example 18 L for "WE800i 18"; without such digits no value |

If the salt level, threshold, progress, water volume or flow comes without a
unit, I use the assignment above. Another unit that is reported explicitly is
shown with the value, but without a unit and device class; a control still
needs a known unit. A value below 0 or above the usual maximum is shown as
sent and noted once per path in the log (level info), without the value
itself. Missing, invalid and non-finite values, and values the device declares
as an error value, never become an invented zero. A failed source is not
replaced by another one.

Low salt compares the whole-number parts of the level and the threshold of
the same circuit, read as floats. At a level of 20.9 percent and a threshold
of 20 percent it is therefore already on. Without a threshold resource I use
the fallback of 20 percent. A known but invalid, failed or stale source stays
unknown. The measured level keeps its decimals. W006 gets no additional
meaning. The separate code E7 is no evidence of the meaning of W006 and does
not replace the numeric salt warning.

A water softener's notifications with the display codes E1 to E10 get a
short, independently worded summary, for example "Salt level low, refill salt
soon" for E7; the link to the error-code search stays next to it. Expected,
untested on a real installation. Other codes such as W006 keep no summary.

### Regeneration phases

I accept lower-, upper- and mixed-case spellings of the seven known codes
`normal`, `refill`, `brine_preparation`, `brine_draw`, `backwash`, `rinse`
and `end`. For example, `BACKWASH` and `Backwash` are recognised as
`backwash` and still shown as "Backwash". The existing enum keys,
translations and entity IDs stay.

This tolerance applies only to the spelling of these ASCII codes and only
after the check of the scalar data form. Extra whitespace, other separators
and unknown texts are not read as a phase. Missing values, objects, lists and
references stay invalid. A later valid answer updates the same entity through
regular polling. The original API response stays unchanged. On/off states and
writes keep their existing checks.

A different spelling was reproduced with synthetic answers; issue #60 does not
yet show it as a real device answer. The preparation for the practical test is
in the [WE800i validation guide](water-softener-validation.md).

### Controls

The salt warning threshold and the holiday mode are enabled by default; the
other controls (plan regeneration, start regeneration) stay disabled by
default. Confirmation on a real device is still pending. They appear only with
matching current write rights, options and limits.

| Control | Behaviour |
|---|---|
| Salt warning threshold | Number with the offered limits within 0 to 100 percent |
| Holiday mode | Switch for the offered codes `on` and `off` |
| Plan regeneration | Number in days; the limits come from the device, without reported limits 1 to 15 days |
| Start regeneration | Separate button for the documented command `on` |

The salt warning threshold and the days until a planned regeneration take
whole numbers only; a value with a fraction is refused before anything is
sent. The limits still come from the device. All writes use the shared check,
serialisation and read-back confirmation. A timeout never leads to a second
start command. The start and the planned regeneration are read back after 2, 4
and 8 seconds (14 s in all), so a slower confirmation is not reported as not
confirmed; after a confirmed planned regeneration the time until the next one
(when found) is read again once, about five seconds later. The *Start
regeneration* button sends its command on every press, also while the
softener still reports it as running, and reads it back. The other controls
send nothing for a value the device already reports. Expected, untested on a
real installation. A cancel button for the regeneration is not offered,
because an offered code `off` alone does not prove a confirmed cancellation.

I use the same scalar data form checks for readings and controls. References,
value lists or objects block the affected controls and their writes even when
write rights and limits fit. Once the answer is valid again, the same
entities can be operated again.

### Diagnostics and confirmation still needed

The diagnostics contain the details about the recognised device profile and the
additional probes. For each softener resource they show schema errors, the unit
and the validity of the value, but no reading, unknown state text or
credentials. They also tell registered, disabled, not loaded, unknown and
unavailable entities apart. Names and entity IDs are not exported. Unknown
dynamic circuit IDs are redacted. The export makes no additional cloud requests.

Still open are checks of an interrupted and recovered connection and the
write tests. Write tests are meant to run one at a time, with the setting
documented, the result in MyBuderus and, where needed, the original value
restored. A manually started regeneration is a real device cycle.

### Consumption and last regeneration

Soft-water consumption comes from the recording
`/recordings/swCircuits/sw1/sensor/water` (cloud only). I read it only on a
plant with a softener circuit and create five period entities (yesterday,
current and previous month, current and previous year, named *Water
consumption … (system recording)*). They are read-only and disabled by
default. If the path does not answer, or answers in a unit other than litres
or cubic metres, no entity exists. I do not derive a total from single flow
readings. Layout, import into the statistics and limits: see
[plant recordings](recordings.md).

The entity *Last regeneration (calculated)* (timestamp, disabled, read-only)
notes the moment `regeneration/enabled` changes from running to not running
and keeps it across restarts. Its accuracy is the polling interval; a
regeneration that starts and ends while Home Assistant is stopped, or between
two readings, is not noticed.

I also read the regeneration log of the softener
(`/swCircuits/sw1/regeneration/log`, with the slow readings) as an optional
path. Where it answers, the entity *Last regeneration* (timestamp, disabled)
shows the newest entry; the recent regenerations (at most 31, newest first)
are in the attribute `regenerations`, which is kept out of the history. An
entry is a date or a date with a time, with or without a time zone. A time
without a zone is read in the gateway's time zone (`/gateway/tzInfo/timeZone`),
else in the one of Home Assistant; this assumption rests on demonstration data
only. Entries more than a day in the future and entries that cannot be read
are dropped; without a usable entry the state is unknown. Where the path does
not answer, no entity is created. The calculated entity stays as a fallback.
Diagnostics show only the form of the log (counts, kind of entries, dropped
entries), never a time.

Both are expected, but untested on a real softener. I would be glad about
feedback on GitHub.

<!-- site:end -->

## Evidence references

### Validation, 23 October 2026 / Prüfung am 23.10.2026

I ran 1,767 automated test cases with 96.70% combined line and branch coverage.
The 40 additional cases cover all seven phases in three casing variants,
invalid values and schemas, entity recovery, and unchanged binary-state rules.
The full suite also passed the existing softener-write, packaging and isolated
ZIP-import checks. Ruff, formatting and strict Mypy passed. I rechecked the
13 softener reference cases, including the unchanged units. These are
synthetic tests; physical WE800i verification remains outstanding.

Ich habe 1.767 automatisierte Testfälle mit 96,70 % kombinierter Code- und
Verzweigungsabdeckung ausgeführt. 40 zusätzliche Fälle prüfen Schreibweisen,
ungültige Daten, die Erholung derselben Entität und unveränderte Binärzustände.
Die bisherigen Schreib- und Paketprüfungen, Ruff, Formatprüfung und striktes
Mypy bestanden ebenfalls. Die 13 Enthärter-Referenzfälle sind erneut
geprüft. Eine Bestätigung am realen WE800i steht weiterhin aus.

### Implementation notes / Umsetzungshinweise

Physical checks remain separate from these implementation notes.

- The sensor, regeneration and holiday resources under `/swCircuits/{sw}/`
  are handled as separate resource groups.
- Next and scheduled regeneration values are day offsets, not clock times.
  Seven named regeneration phases are known.
- Remaining regeneration time without a unit is interpreted as seconds.
- [Resource implementation inventory](resource-inventory.md).
