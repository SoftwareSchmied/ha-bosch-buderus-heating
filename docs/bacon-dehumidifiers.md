<!-- site:en -->

# Additional cloud dehumidifiers

The integration supports connected Dry 4000i, 6000i and 8000i devices through
the existing [account connection](bacon-connection.md).
An identified, selected device receives a native Home Assistant humidifier
with the dehumidifier device class. Its actual capabilities determine the
available modes, target range and additional readings or controls.

## Identification and controls

| Family | Case-sensitive `appliance.type` prefixes |
| --- | --- |
| Dry 4000i | `Dry 4000i`, `dry_4000i_v2` |
| Dry 6000i | `Dry 6000i`, `dry_6000i_v2` |
| Dry 8000i | `Dry 8000i`, `dry_8000i_v2` |

A type prefix establishes a family contract, not the presence of every
optional function. Device names and similar model numbers do not establish
compatibility. Existing PointT humidity sensors do not become dehumidifiers.

| HA control | State field | Rules |
| --- | --- | --- |
| Dehumidifier on/off | `powerEnabled` | Boolean; switching power preserves the program and settings |
| Operating mode | `opMode` | Offered subset of `auto`, `night`, `laundry` |
| Target humidity | `humiditySetpoint` | Integer percentage within current minimum, maximum and step |
| Child lock | `childLockEnabled` | Separate switch if explicitly writable and currently reported |
| Display | `displayEnabled` | Separate switch if explicitly writable and currently reported |

Each write requires current metadata and explicit `ro=false`. Missing rights
mean read-only. The target contract establishes percentage even if its unit
is omitted; a conflicting unit is rejected. Integer bounds must fit within
0..100%. An omitted step means 1. The maximum is limited to the last valid
grid point. Out-of-grid requests are rejected without rounding. Reported
targets outside that range remain unknown.

Target changes are admitted in Auto and Night. Laundry is a separate program;
its stored target remains readable but is not editable through this adapter.
Selecting Laundry preserves the device's existing laundry timer. It does not
promise continuous operation or reset the deadline. The HA humidifier platform
does not provide a feature flag to disable just the target control; requests
are still checked and rejected when target editing is unavailable.

Fan and pump commands are not offered. A writable field alone does not
establish the complete action contract. There is no generic write service that
bypasses these restrictions.

### Switching times and laundry end

| Entity | State field | Rules |
| --- | --- | --- |
| Switch-on time, Switch-off time, Laundry end (sensors) | `onTimestamp`, `offTimestamp`, `laundryModeTimestamp` | The time the unit reports, from whole seconds since 1970; 0 is none; created once declared |
| Switch on in, Switch off in, Laundry end in (numbers, configuration) | the same fields | Minutes from now (0 to 1440, the laundry end at least 1); sent as a time on a full minute, at least 10 seconds ahead; 0 clears a switch-on or switch-off time; never the same minute as the other switching time |

A number exists only where the unit declares the field writable with a valid
value and no step other than 60 seconds. Like every write it reads fresh
state first and needs the unit's report of the new time.

## Readings and operating state

| Reading | Source | Interpretation |
| --- | --- | --- |
| Relative humidity | Sensor `relHumidity` | 0..100 with explicit `%` unit, also with decimals, independent of target |
| Room temperature | Sensor `roomTemperature` | Numeric Celsius/Fahrenheit reading, normalized to Celsius |
| Water tank full | Sensor `waterTankFull` | Explicit boolean |
| Defrosting | Sensor `defrostingActive` | Explicit boolean |
| Condensate pump running | Sensor `condensatePumpRunning` | Explicit boolean, observation only |
| Idle state | Sensor `idleState` | Explicit boolean, no humidity comparison |
| Reported device error | Information `errorInfo` (or `error`) | Object means reported error, with its display code, cause code and severity as attributes; explicit null or no field means none |

Temperature accepts `C`, `degC`, `Celsius`, `°C`, `ºC`, `degF`, `°F`, `ºF` and
`Fahrenheit`, also in another letter case (`celsius`); a bare `F` stays unknown.
Home Assistant handles the selected display unit. The local plausible room
temperature envelope is -50..70 °C. Missing values, unknown units, invalid
types and values outside declared bounds remain unavailable. Like the Air
purifier contract, Dry relative humidity may come with decimals.

The operating-status sensor prioritizes a reported error, full tank and
defrosting, then power off, then the explicit idle report. Normal operation
requires current state and sensor data, known mode, explicit error clearance,
and explicit false reports for tank-full and defrosting. HA action is `idle`
or `drying` only under those conditions. `drying` describes the reported
operating state; it is not a separate compressor or condensate-flow reading.
I never infer operation or reaching the target from humidity alone.

Blocked or unknown states have no normal HA action. When power is explicitly
off, HA action is `off`; the separate status and binary sensors can still
show a full tank or reported error. Unknown error codes are not silently
classified as harmless. The codes of a fault (display code, cause code and
the severity from its class: locking, blocking, warning, maintenance or
general) are attributes of the error sensor and of the
[fault sensor](bacon-connection.md#information-fields); no text is stored.
Malformed error information remains unknown. The stored
information the cloud redelivers after a restart counts: it is the
last one the unit sent, so status and fault are shown at once instead of only
after the unit's next message. An explicit null there means no fault, but it
never clears a fault that is already known; only a live message does.

## Freshness, writes and diagnostics

The existing information, metadata, sensor and shadow streams are reused.
No additional cloud queries or polling intervals are introduced. Online
status comes from the newest information message (see
[the connection foundation](bacon-connection.md)).
State and sensor freshness are required independently; reported state fields
expire after 15 minutes and sensor fields after one hour. Old, duplicate and
retained sensor
messages cannot refresh readings. Sensor envelopes contain timestamped items;
the newest item extends non-null fields in the existing sample. Omitted fields
retain their own age and expire independently. Model and connection changes
prevent reuse of fields from the previous device or connection.

Each write reads fresh state under the device lock and rechecks the exact
model, current rights, capabilities, options and range. It sends only one
requested field and requires a newer matching reported state. A desired-only
acknowledgement is insufficient. Cancellation, rejection, timeout and
disconnect never cause replay. A later read can resolve uncertainty.
There is no proven compare-and-swap token; confirmation shows convergence,
not exclusive ownership of a concurrent external change to the same field.

New capabilities can add entities during operation. Existing IDs, device
association, user names and disabled settings survive reconnects and reloads.
The diagnostics contain aggregate `dehumidifiers` counts by known family for
identification, current metadata and current sensor streams. Counts describe
reception, not the HA entity registry. No values, errors, settings, names, raw
model strings or identifiers are included.

## Validation and physical checks

The `dry_4000i` and `dry_8000i` fixtures are synthetic capability profiles,
not captures of retail devices. Tests cover all six prefixes, different
ranges and modes, measured versus target humidity, units, invalid data,
unknown errors, idle and blocked states, fresh write validation, external
changes, missing/delayed confirmations, cancellation and recovery. Native
HA services, DE/EN translations and registry continuity are tested. Both
profiles also use the real aiomqtt MQTT 5 codec with a local WebSocket broker.

The account I checked during development had no such devices, and I have not
run this support on a physical Dry device myself. An owner reported the
controls of a Bosch Dry 6000i as working (see
[confirmed installations](confirmed-installations.md#additional-devices)).
The other families, and the details of each, still need confirmation of
actual capabilities, message frequency, units, displayed states and control
effects. This support is part of the integration.

<!-- site:de -->

## Deutsch

Die Integration unterstützt vernetzte Geräte Dry 4000i, 6000i und 8000i über
die bestehende [Kontoverbindung](bacon-connection.md).
Ein erkanntes, ausgewähltes Gerät erhält einen nativen Luftbefeuchter in Home
Assistant mit der Geräteklasse Entfeuchter. Seine tatsächlichen Fähigkeiten
bestimmen die verfügbaren Betriebsarten, den Sollwertbereich und zusätzliche
Messwerte oder Bedienelemente.

### Erkennung und Bedienelemente

| Familie | Präfixe von `appliance.type` (Groß-/Kleinschreibung beachtet) |
| --- | --- |
| Dry 4000i | `Dry 4000i`, `dry_4000i_v2` |
| Dry 6000i | `Dry 6000i`, `dry_6000i_v2` |
| Dry 8000i | `Dry 8000i`, `dry_8000i_v2` |

Ein Typpräfix legt einen Vertrag der Familie fest, nicht das Vorhandensein
jeder optionalen Funktion. Gerätenamen und ähnliche Modellnummern belegen keine
Kompatibilität. Vorhandene PointT-Feuchtesensoren werden nicht zu Entfeuchtern.

| Bedienelement in Home Assistant | Zustandsfeld | Regeln |
| --- | --- | --- |
| Entfeuchter ein/aus | `powerEnabled` | Ein/Aus-Wert; das Schalten erhält Programm und Einstellungen |
| Betriebsart | `opMode` | Angebotene Auswahl aus `auto`, `night`, `laundry` |
| Ziel-Luftfeuchte | `humiditySetpoint` | Ganzzahliger Prozentwert innerhalb von aktuellem Minimum, Maximum und Schrittweite |
| Kindersicherung | `childLockEnabled` | Eigener Schalter, wenn ausdrücklich beschreibbar und aktuell gemeldet |
| Display | `displayEnabled` | Eigener Schalter, wenn ausdrücklich beschreibbar und aktuell gemeldet |

Jeder Schreibzugriff braucht aktuelle Metadaten und ausdrücklich `ro=false`.
Fehlende Rechte bedeuten schreibgeschützt. Der Vertrag des Sollwerts legt
Prozent fest, auch wenn die Einheit fehlt; eine widersprechende Einheit wird
abgelehnt. Ganzzahlige Grenzen müssen innerhalb von 0..100 % liegen. Eine
fehlende Schrittweite bedeutet 1. Das Maximum wird auf den letzten gültigen
Rasterpunkt begrenzt. Anfragen außerhalb des Rasters werden ohne Rundung
abgelehnt. Gemeldete Sollwerte außerhalb dieses Bereichs bleiben unbekannt.

Sollwertänderungen sind in Automatik und Nachtbetrieb zugelassen.
Wäschetrocknung ist ein eigenes Programm; sein gespeicherter Sollwert bleibt
lesbar, lässt sich über diese Anbindung aber nicht ändern. Die Wahl von
Wäschetrocknung behält den vorhandenen Wäsche-Timer des Geräts. Sie verspricht
keinen Dauerbetrieb und setzt die Endzeit nicht zurück. Die
Luftbefeuchter-Plattform von Home Assistant hat keine Funktionskennung, mit der
sich nur das Sollwert-Bedienelement abschalten ließe; Anfragen werden trotzdem
geprüft und abgelehnt, wenn die Sollwertänderung nicht verfügbar ist.

Lüfter- und Pumpenbefehle werden nicht angeboten. Ein beschreibbares Feld
allein belegt noch nicht den vollständigen Vertrag einer Aktion. Es gibt
keinen allgemeinen Schreibdienst, der diese Einschränkungen umgeht.

#### Schaltzeiten und Ende der Wäschetrocknung

| Entität | Zustandsfeld | Regeln |
| --- | --- | --- |
| Einschaltzeit, Ausschaltzeit, Ende Wäschetrocknung (Sensoren) | `onTimestamp`, `offTimestamp`, `laundryModeTimestamp` | Der Zeitpunkt, den das Gerät meldet, aus ganzen Sekunden seit 1970; 0 ist keiner; entsteht, sobald deklariert |
| Einschalten in, Ausschalten in, Wäschetrocknung endet in (Zahlen, Konfiguration) | dieselben Felder | Minuten ab jetzt (0 bis 1440, das Ende der Wäschetrocknung mindestens 1); gesendet als Zeitpunkt auf einer vollen Minute, mindestens 10 Sekunden voraus; 0 löscht eine Ein- oder Ausschaltzeit; nie dieselbe Minute wie die andere Schaltzeit |

Eine Zahl gibt es nur, wo das Gerät das Feld als schreibbar mit gültigem Wert
und ohne andere Schrittweite als 60 Sekunden deklariert. Wie jeder
Schreibzugriff liest sie zuerst den Zustand frisch und braucht die Meldung des
neuen Zeitpunkts durch das Gerät.

### Messwerte und Betriebszustand

| Messwert | Quelle | Auslegung |
| --- | --- | --- |
| Relative Luftfeuchtigkeit | Sensor `relHumidity` | 0..100 mit ausdrücklicher Einheit `%`, auch mit Nachkommastellen, unabhängig vom Sollwert |
| Raumtemperatur | Sensor `roomTemperature` | Zahlenwert in Celsius/Fahrenheit, auf Celsius normalisiert |
| Wasserbehälter voll | Sensor `waterTankFull` | Ausdrücklicher Ein/Aus-Wert |
| Abtauen | Sensor `defrostingActive` | Ausdrücklicher Ein/Aus-Wert |
| Kondensatpumpe läuft | Sensor `condensatePumpRunning` | Ausdrücklicher Ein/Aus-Wert, nur Beobachtung |
| Ruhezustand | Sensor `idleState` | Ausdrücklicher Ein/Aus-Wert, kein Vergleich der Luftfeuchte |
| Gemeldeter Gerätefehler | Information `errorInfo` (oder `error`) | Ein Objekt bedeutet gemeldeter Fehler, mit Anzeigecode, Ursachencode und Schweregrad als Attributen; ausdrücklich null oder kein Feld bedeutet keiner |

Die Temperatur akzeptiert `C`, `degC`, `Celsius`, `°C`, `ºC`, `degF`, `°F`,
`ºF` und `Fahrenheit`, auch in anderer Groß-/Kleinschreibung (`celsius`); ein
bloßes `F` bleibt unbekannt. Die gewählte Anzeigeeinheit übernimmt Home
Assistant. Der eigene plausible Bereich der Raumtemperatur ist -50..70 °C.
Fehlende Werte, unbekannte Einheiten, ungültige Typen und Werte außerhalb der
deklarierten Grenzen bleiben nicht verfügbar. Wie beim Vertrag der
Air-Luftreiniger darf die relative Luftfeuchtigkeit der Dry-Geräte
Nachkommastellen haben.

Der Sensor für den Betriebszustand gewichtet zuerst einen gemeldeten Fehler,
einen vollen Behälter und das Abtauen, dann das Ausschalten, dann die
ausdrückliche Meldung des Ruhezustands. Normaler Betrieb setzt aktuelle
Zustands- und Sensordaten, eine bekannte Betriebsart, eine ausdrückliche
Entwarnung beim Fehler und ausdrückliche Falsch-Meldungen für vollen Behälter
und Abtauen voraus. Die Aktion in Home Assistant ist nur unter diesen
Bedingungen `idle` oder `drying`. `drying` beschreibt den gemeldeten
Betriebszustand; es ist kein eigener Messwert für Kompressor oder
Kondensatfluss. Betrieb oder Erreichen des Sollwerts leite ich nie allein aus
der Luftfeuchte ab.

Blockierte oder unbekannte Zustände haben keine normale Aktion in Home
Assistant. Ist das Gerät ausdrücklich ausgeschaltet, ist die Aktion `off`; die
getrennten Status- und Binärsensoren können trotzdem einen vollen Behälter oder
einen gemeldeten Fehler zeigen. Unbekannte Fehlercodes werden nicht
stillschweigend als harmlos eingestuft. Die Codes einer Störung (Anzeigecode,
Ursachencode und der Schweregrad aus ihrer Klasse: verriegelnd, blockierend,
Warnung, Wartung oder allgemein) sind Attribute des Fehlersensors und des
[Störungssensors](bacon-connection.md#information-fields); Texte werden nicht
gespeichert. Fehlerhafte Fehlerangaben bleiben unbekannt. Die gespeicherte Informationsmeldung, die die Cloud nach
einem Neustart erneut zustellt, zählt: Sie ist die letzte, die das Gerät
gesendet hat, sodass Status und Fehler sofort erscheinen statt erst nach der
nächsten Meldung des Geräts. Ein ausdrückliches null darin bedeutet kein Fehler,
löscht aber nie einen bereits bekannten Fehler; das kann nur eine Live-Meldung.

### Aktualität, Schreibzugriffe und Diagnose

Die vorhandenen Informations-, Metadaten-, Sensor- und Shadow-Datenströme
werden wiederverwendet. Es kommen keine zusätzlichen Cloud-Abfragen oder
Abfrageintervalle hinzu. Der Online-Status stammt aus der neuesten
Informationsmeldung (siehe [Grundlage der Verbindung](bacon-connection.md)).
Zustand und Sensoren müssen unabhängig voneinander aktuell sein; gemeldete
Zustandsfelder verfallen nach 15 Minuten, Sensorfelder nach einer Stunde. Alte,
doppelte und gespeicherte (retained) Sensormeldungen können keine Messwerte
auffrischen. Die Hüllen der Sensormeldungen enthalten Einträge mit Zeitstempel;
der neueste Eintrag ergänzt die vorhandene Messung um seine Felder ohne
Nullwerte. Ausgelassene Felder behalten ihr eigenes Alter und verfallen
unabhängig. Ein Wechsel von Modell oder Verbindung verhindert, dass Felder des
vorherigen Geräts oder der vorherigen Verbindung weiterverwendet werden.

Jeder Schreibzugriff liest den Zustand frisch unter der Gerätesperre und prüft
genaues Modell, aktuelle Rechte, Fähigkeiten, Optionen und Bereich erneut. Er
sendet nur ein angefordertes Feld und verlangt einen neueren, passenden
gemeldeten Zustand. Eine reine Annahme des gewünschten Zustands reicht nicht.
Abbruch, Ablehnung, Zeitüberschreitung und Verbindungsabbruch lösen nie eine
Wiederholung aus. Ein späteres Lesen kann die Unsicherheit auflösen. Es gibt
kein belegtes Compare-and-Swap-Token; die Bestätigung zeigt das Erreichen des
Zielzustands, nicht, dass eine gleichzeitige fremde Änderung desselben Felds
ausgeschlossen ist.

Neue Fähigkeiten können während des Betriebs Entitäten hinzufügen. Bestehende
IDs, Gerätezuordnung, eigene Namen und Deaktivierungen überstehen
Wiederverbindungen und Neuladen. Die Diagnose enthält zusammengefasste Zähler
`dehumidifiers` je bekannter Familie für Erkennung, aktuelle Metadaten und
aktuelle Sensordatenströme. Die Zähler beschreiben den Empfang, nicht das
Entitätsregister von Home Assistant. Werte, Fehler, Einstellungen, Namen, rohe
Modellbezeichnungen oder Kennungen sind nicht enthalten.

### Prüfung und Prüfungen am Gerät

Die Testdaten `dry_4000i` und `dry_8000i` sind synthetische Fähigkeitsprofile,
keine Mitschnitte von Handelsgeräten. Die Tests decken alle sechs Präfixe,
unterschiedliche Bereiche und Betriebsarten, gemessene gegenüber gewünschter
Luftfeuchte, Einheiten, ungültige Daten, unbekannte Fehler, Ruhe- und
blockierte Zustände, die Prüfung frischer Schreibzugriffe, fremde Änderungen,
fehlende und verspätete Bestätigungen, Abbruch und Wiederherstellung ab. Native
Dienste in Home Assistant, die deutschen und englischen Übersetzungen und der
Fortbestand im Register sind getestet. Beide Profile nutzen außerdem den echten
aiomqtt-Codec für MQTT 5 mit einem lokalen WebSocket-Broker.

Das Konto, das ich bei der Entwicklung geprüft habe, hatte keine solchen
Geräte, und ich habe diese Unterstützung nicht selbst an einem echten
Dry-Gerät betrieben. Ein Besitzer hat die Bedienung eines Bosch Dry 6000i als
funktionierend gemeldet (siehe
[bestätigte Installationen](confirmed-installations.de.md#weitere-geräte)).
Für die übrigen Familien und die Einzelheiten jeder Familie müssen
tatsächliche Fähigkeiten, Meldehäufigkeit, Einheiten, angezeigte Zustände und
die Wirkung der Bedienelemente noch bestätigt werden. Die Unterstützung ist
Teil der Integration.
