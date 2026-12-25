<!-- site:en -->

# Additional cloud air purifiers

The integration supports seven connected Air purifier families through the
existing [account connection](bacon-connection.md). Each selected,
identified device receives a native Home Assistant fan. Optional readings and
controls depend on that device's current metadata and reported values.

## Identification

| Family | Case-sensitive `appliance.type` prefixes | Filter warning / replace |
| --- | --- | --- |
| Air 1001i | `Air 1001i`, `air_1001i_v2` | At or below 30% / 0% |
| Air 2000i | `air_2000i` | At or below 50% / 20% |
| Air 2001i | `Air 2001i`, `air_2001i_v2` | At or below 50% / 20% |
| Air 4000i | `air_4000i` | At or below 50% / 20% |
| Air 4001i | `Air 4001i`, `air_4001i_v2` | At or below 50% / 20% |
| Air 6000i | `air_6000i` | At or below 50% / 20% |
| Air 6001i | `Air 6001i`, `air_6001i_v2` | At or below 50% / 20% |

These identifiers establish the family contract. They do not establish that
every model offers all the functions below. The Air 4000i reports itself as
`air_4000i`, which this table covers. A custom device name does not
prove compatibility. The unconnected Air 4000 is not inferred from Air 4000i.

## Native controls

| HA function | Reported state field | Behavior |
| --- | --- | --- |
| Fan on/off | `powerEnabled` | Changes only power and retains the stored preset |
| Fan preset | `opMode` | Offered subset of `auto`, `manual`, `silent` |
| Fan stage, boxed number | `fanSpeed` | Positive integer stage with the device's minimum, maximum and step |
| Child lock | `childLockEnabled` | Independent boolean switch |
| Display | `displayEnabled` | Independent boolean switch |
| Light ring | `lightEnabled` | Independent boolean switch |
| Ambient light in standby | `ambientLightOnInStandby` | Independent boolean switch |
| Ambient light in silent mode | `ambientLightOnInSleep` | Independent boolean switch |
| Ambient light color | `lightMode` | Offered colors: warm/neutral/cool white, blue, purple, orange, red |
| Ambient light brightness | `lightIntensity` | Integer percentage, only with explicit `%` metadata |
| Switch-on timer, Switch-off timer | `onTimer`, `offTimer` | Minutes until the purifier switches on or off, 0 stops it; enabled by default |
| Reset filter (effect unconfirmed) | `filterReset` | Button that sets the flag once; disabled by default |

Fan stage is a discrete setting. The fan has no percentage control or invented
percentage display. Change the preset to Manual for manual operation; changing
the separate stage sends only that stage and preserves the current preset.
Selecting a preset alone also preserves power. The HA turn-on service can
combine power and a requested preset in one validated patch. Turning on
without a preset requires a known, currently offered stored preset.

Each additional control needs explicit `ro=false`, its own metadata and a
valid current value. Missing `ro` means read-only. Integer limits and a valid
grid are required; omitted step means 1 under the integer contract. Inputs
outside the grid are rejected without rounding. Local numeric envelopes are
1..100 for fan stages and 0..100% for brightness. These are implementation
guards, not manufacturer claims about the available levels.

The color select implements the separate color command. It does not offer
the `off` or `auto` light-ring mode commands, whose full behavior also changes
other light settings. In either of those modes, no color is selected. The
combined light-ring mode change remains unavailable.

**Timers and filter reset (expected, untested on a real unit).** A timer is
offered when the purifier declares `onTimer` or `offTimer` writable with integer
limits within one day (unit omitted or minutes; the minimum defaults to 0) and
reports a whole number of minutes. A new time must lie on the declared grid (for
example 0 to 720 in steps of 60); 0 stops the timer, and a running timer may
show minutes off that grid. The *Reset filter (effect unconfirmed)* button
exists when the purifier declares `filterReset` writable and reports it as on or
off. A press sends `filterReset: true` once and waits until the purifier reports
the flag again; an unconfirmed press is never sent again, and its open flag is
taken back once. A press sends the flag also while the purifier still reports it
as set; the acknowledgement of the cloud alone does not confirm it. Every other
control still sends nothing for a value the purifier already reports. Whether
the purifier then resets its remaining filter life is not confirmed, which is
why the button is disabled by default and says so in its name. If the purifier
is also paired with Home Assistant through Matter, the same functions appear
there a second time.

**Switching times and schedule (expected, untested on a real unit).** Where the
purifier declares `onTimestamp` or `offTimestamp`, the sensors *Switch-on
time* and *Switch-off time* show that time (whole seconds since 1970, 0 is
none), and where it declares the field writable a number *Switch on in* or
*Switch off in* sets it as minutes from now, as described for the
[dehumidifiers](bacon-dehumidifiers.md#switching-times-and-laundry-end). These
entities start disabled, because the minute timers above already cover them.
The integration also asks each purifier for its schedule (`shadows/schedule`)
with every round of state reads. The diagnostic binary sensor *Schedule*
(disabled by default) is on while the schedule is switched on; its attributes
are the active schedule's number and each schedule's mode and days as sent,
without the schedule names. The schedule is shown only: it is not written.
The fault sensor and the version fields are described with the
[connection](bacon-connection.md#information-fields).

## Readings and units

| Reading | Sensor field | Interpretation |
| --- | --- | --- |
| Air quality | `airQuality` | 1 good, 2 fair, 3 poor, 4 bad; unitless category |
| PM2.5 | `pm2_5`, alias `pm2.5` | Concentration, also with decimals; explicit µg/m³ or mg/m³, normalized to µg/m³ |
| TVOC value | `tvoc` | Unscaled number (also with decimals) without a fabricated concentration unit or AQI class |
| Room temperature | `roomTemperature` | Floating-point Celsius/Fahrenheit reading, normalized to Celsius |
| Relative humidity | `relHumidity` | Floating-point value with explicit `%` metadata |
| Remaining filter life | `filterCapacity` | Remaining percentage, 0..100; not accumulated operating hours |
| Filter status | `filterCapacity` | Derived from the family-specific thresholds above |

Air quality is read independently. I do not substitute PM2.5 or TVOC for it.
PM2.5 accepts `µg/m3`, `µg/m³`, `mg/m3` and `mg/m³`; milligrams are multiplied
by 1,000 once. Both spellings of the PM2.5 field are supported. Conflicting
values or metadata under the two names make the reading unavailable.

Temperature accepts `C`, `degC`, `Celsius`, `°C`, `ºC`, `degF`, `°F`, `ºF` and
`Fahrenheit`, also in another letter case (`celsius`); a bare `F` stays unknown.
Home Assistant handles the selected display unit. The local room-temperature
guard is -50..70 °C. Humidity and filter percentage remain within 0..100.
Filter metadata may omit its unit because the field's percentage meaning is
established independently; a conflicting hours/days unit is rejected. Air
quality and TVOC require no declared unit. An unknown physical TVOC unit is
not silently discarded. Malformed, missing, nonfinite and out-of-bound
values remain unavailable instead of becoming zero. Filter life uses
measurement statistics, never a cumulative counter or a predicted end date.

## Freshness, writes and diagnostics

Metadata, state and sensor messages use the shared connection. New metadata
can add optional entities while running. Existing identities survive missing
capabilities, reconnects and reloads, including user names and disabled flags.
Online status comes from the newest information message (see
[the connection foundation](bacon-connection.md)). Reported state fields expire after 15 minutes and sensor fields after
one hour; old, duplicate and retained sensor messages do not refresh
readings. Sensor envelopes contain timestamped items; the newest item extends
non-null fields in the existing sample. Omitted fields retain their own age
and expire independently. A model or connection change prevents reuse of
fields from the previous device or connection.

Every write reads fresh state under the device lock and rechecks the exact
model, current metadata, rights, options and bounds. Only requested fields
are sent. A newer matching reported state confirms the result. Desired-only
acknowledgements, rejection, cancellation, timeout and disconnect never cause
replay. Uncertainty disables state controls until a subsequent read resolves
it; independent fresh sensor observations remain usable. The transport has
no proven compare-and-swap token, so convergence does not establish exclusive
ownership of a simultaneous external change to the same field.

The diagnostics contain aggregate `air_purifiers` counts per known family:
identified devices, current metadata and current sensor streams. They add no
requests and include no raw model strings, IDs, measured values, settings or
names. These counts describe data reception, not the HA entity registry.

## Validation and remaining device checks

The `air_1001i` and `air_6001i` fixtures are explicitly synthetic. Their basic
and extended capabilities are test inputs, not observations of those retail
models. Tests exercise all seven family mappings and filter thresholds,
individual metadata, units and aliases, invalid values, late discovery,
changing rights and limits, concurrency, lost confirmations and reconnects.
Native HA services exercise fan, number, switch and select in German and
English, translations and registry continuity. Both profiles also use the
real aiomqtt MQTT 5 codec against a local WebSocket broker.

The account I checked during development contained no such devices, and I
have not run this support on a real air purifier myself. Each family still
needs confirmation of identification, actual capabilities, units, message
frequency, displayed values and the effects of its controls. This support is
part of the integration.

<!-- site:de -->

## Deutsch

Die Integration unterstützt sieben vernetzte Familien von Luftreinigern (Air)
über die bestehende [Kontoverbindung](bacon-connection.md). Jedes ausgewählte,
erkannte Gerät erhält einen nativen Lüfter in Home Assistant. Optionale
Messwerte und Bedienelemente hängen von den aktuellen Metadaten und gemeldeten
Werten dieses Geräts ab.

### Erkennung

| Familie | Präfixe von `appliance.type` (Groß-/Kleinschreibung beachtet) | Filterwarnung / Filterwechsel |
| --- | --- | --- |
| Air 1001i | `Air 1001i`, `air_1001i_v2` | bei 30 % oder darunter / 0 % |
| Air 2000i | `air_2000i` | bei 50 % oder darunter / 20 % |
| Air 2001i | `Air 2001i`, `air_2001i_v2` | bei 50 % oder darunter / 20 % |
| Air 4000i | `air_4000i` | bei 50 % oder darunter / 20 % |
| Air 4001i | `Air 4001i`, `air_4001i_v2` | bei 50 % oder darunter / 20 % |
| Air 6000i | `air_6000i` | bei 50 % oder darunter / 20 % |
| Air 6001i | `Air 6001i`, `air_6001i_v2` | bei 50 % oder darunter / 20 % |

Diese Kennungen legen den Vertrag der Familie fest. Sie belegen nicht, dass
jedes Modell alle unten beschriebenen Funktionen bietet. Der Air 4000i meldet
sich als `air_4000i`, was diese Tabelle abdeckt. Ein eigener Gerätename belegt
keine Kompatibilität. Der nicht vernetzte Air 4000 wird nicht aus dem Air 4000i
abgeleitet.

### Native Bedienelemente

| Funktion in Home Assistant | Gemeldetes Zustandsfeld | Verhalten |
| --- | --- | --- |
| Lüfter ein/aus | `powerEnabled` | Ändert nur Ein/Aus und behält die gespeicherte Voreinstellung |
| Voreinstellung des Lüfters | `opMode` | Angebotene Auswahl aus `auto`, `manual`, `silent` |
| Lüfterstufe, Zahlenfeld | `fanSpeed` | Positive ganzzahlige Stufe mit Minimum, Maximum und Schrittweite des Geräts |
| Kindersicherung | `childLockEnabled` | Unabhängiger Ein/Aus-Schalter |
| Display | `displayEnabled` | Unabhängiger Ein/Aus-Schalter |
| Lichtring | `lightEnabled` | Unabhängiger Ein/Aus-Schalter |
| Ambientebeleuchtung im Bereitschaftsbetrieb | `ambientLightOnInStandby` | Unabhängiger Ein/Aus-Schalter |
| Ambientebeleuchtung im Ruhemodus | `ambientLightOnInSleep` | Unabhängiger Ein/Aus-Schalter |
| Farbe der Ambientebeleuchtung | `lightMode` | Angebotene Farben: Warmweiß, Neutralweiß, Kaltweiß, Blau, Violett, Orange, Rot |
| Helligkeit der Ambientebeleuchtung | `lightIntensity` | Ganzzahliger Prozentwert, nur mit ausdrücklicher `%`-Metadatenangabe |
| Einschalt-Timer, Ausschalt-Timer | `onTimer`, `offTimer` | Minuten, bis der Luftreiniger ein- oder ausschaltet, 0 stoppt den Timer; standardmäßig aktiviert |
| Filter zurücksetzen (Wirkung unbestätigt) | `filterReset` | Taste, die das Kennzeichen einmal setzt; standardmäßig deaktiviert |

Die Lüfterstufe ist eine diskrete Einstellung. Der Lüfter hat keine
Prozentsteuerung und keine erfundene Prozentanzeige. Für manuellen Betrieb
stelle die Voreinstellung auf Manuell; eine Änderung der separaten Stufe sendet
nur diese Stufe und behält die aktuelle Voreinstellung. Die reine Wahl einer
Voreinstellung behält ebenfalls den Ein/Aus-Zustand. Der Einschaltdienst von
Home Assistant kann Ein/Aus und eine gewünschte Voreinstellung in einem
geprüften Patch verbinden. Einschalten ohne Voreinstellung verlangt eine
bekannte, aktuell angebotene gespeicherte Voreinstellung.

Jedes zusätzliche Bedienelement braucht ausdrücklich `ro=false`, eigene
Metadaten und einen gültigen aktuellen Wert. Ein fehlendes `ro` bedeutet
schreibgeschützt. Ganzzahlige Grenzen und ein gültiges Raster sind Pflicht;
eine fehlende Schrittweite bedeutet laut Ganzzahlvertrag 1. Eingaben außerhalb
des Rasters werden ohne Rundung abgelehnt. Die eigenen Zahlenbereiche sind
1..100 für Lüfterstufen und 0..100 % für die Helligkeit. Das sind Schutzgrenzen
der Umsetzung, keine Herstellerangaben zu den verfügbaren Stufen.

Die Farbauswahl setzt den getrennten Farbbefehl um. Sie bietet nicht die
Lichtring-Befehle `off` oder `auto` an, deren volles Verhalten auch andere
Lichteinstellungen ändert. In beiden Modi ist keine Farbe ausgewählt. Der
kombinierte Wechsel des Lichtring-Modus bleibt nicht verfügbar.

**Timer und Filter zurücksetzen (erwartet, an einem echten Gerät ungetestet).**
Ein Timer wird angeboten, wenn der Luftreiniger `onTimer` oder `offTimer` als
beschreibbar deklariert, mit ganzzahligen Grenzen innerhalb eines Tages
(Einheit fehlt oder Minuten; das Minimum ist standardmäßig 0), und eine ganze
Zahl von Minuten meldet. Eine neue Zeit muss auf dem deklarierten Raster liegen
(zum Beispiel 0 bis 720 in Schritten von 60); 0 stoppt den Timer, und ein
laufender Timer kann Minuten außerhalb dieses Rasters zeigen. Die Taste *Filter
zurücksetzen (Wirkung unbestätigt)* gibt es, wenn der Luftreiniger
`filterReset` als beschreibbar deklariert und als an oder aus meldet. Ein Druck
sendet `filterReset: true` einmal und wartet, bis der Luftreiniger das
Kennzeichen wieder meldet; ein unbestätigter Druck wird nie erneut gesendet,
und sein offenes Kennzeichen nehme ich einmal zurück. Ein Druck sendet das
Kennzeichen auch dann, wenn der Luftreiniger es noch als gesetzt meldet;
die Bestätigung der Cloud allein bestätigt ihn nicht. Alle anderen
Bedienelemente senden weiterhin nichts für einen Wert, den der Luftreiniger
bereits meldet. Ob der Luftreiniger danach seine Filterrestlebensdauer
zurücksetzt, ist nicht bestätigt; deshalb ist die Taste standardmäßig
deaktiviert und sagt das in ihrem Namen. Ist der Luftreiniger zusätzlich per
Matter mit Home Assistant verbunden, erscheinen dieselben Funktionen dort ein
zweites Mal.

**Schaltzeiten und Zeitplan (erwartet, an einem echten Gerät ungetestet).** Wo
der Luftreiniger `onTimestamp` oder `offTimestamp` deklariert, zeigen die
Sensoren *Einschaltzeit* und *Ausschaltzeit* diesen Zeitpunkt (ganze Sekunden
seit 1970, 0 ist keiner), und wo er das Feld als beschreibbar deklariert, setzt
eine Zahl *Einschalten in* oder *Ausschalten in* ihn als Minuten ab jetzt, wie
bei den [Luftentfeuchtern](bacon-dehumidifiers.md#schaltzeiten-und-ende-der-wäschetrocknung)
beschrieben. Diese Entitäten sind standardmäßig deaktiviert, weil die
Minuten-Timer oben sie schon abdecken. Die Integration fragt außerdem bei jeder
Runde des Zustandslesens den Zeitplan jedes Luftreinigers ab
(`shadows/schedule`). Der Diagnose-Binärsensor *Zeitplan* (standardmäßig
deaktiviert) ist an, solange der Zeitplan eingeschaltet ist; seine Attribute
sind die Nummer des aktiven Zeitplans sowie Modus und Tage jedes Zeitplans wie
gesendet, ohne die Namen der Zeitpläne. Der Zeitplan wird nur gezeigt, nicht
geschrieben. Störungssensor und Versionsfelder sind bei der
[Verbindung](bacon-connection.md#information-fields) beschrieben.

### Messwerte und Einheiten

| Messwert | Sensorfeld | Auslegung |
| --- | --- | --- |
| Luftqualität | `airQuality` | 1 gut, 2 mittel, 3 schwach, 4 schlecht; Kategorie ohne Einheit |
| PM2,5 | `pm2_5`, Alias `pm2.5` | Konzentration, auch mit Nachkommastellen; ausdrücklich µg/m³ oder mg/m³, auf µg/m³ normalisiert |
| TVOC-Wert | `tvoc` | Unskalierte Zahl (auch mit Nachkommastellen) ohne erfundene Konzentrationseinheit oder AQI-Klasse |
| Raumtemperatur | `roomTemperature` | Gleitkommawert in Celsius/Fahrenheit, auf Celsius normalisiert |
| Relative Luftfeuchtigkeit | `relHumidity` | Gleitkommawert mit ausdrücklicher `%`-Metadatenangabe |
| Filterrestlebensdauer | `filterCapacity` | Verbleibender Prozentwert, 0..100; keine aufsummierten Betriebsstunden |
| Filterstatus | `filterCapacity` | Abgeleitet aus den familienspezifischen Schwellen oben |

Die Luftqualität wird unabhängig gelesen. Ich ersetze sie nicht durch PM2,5
oder TVOC. PM2,5 akzeptiert `µg/m3`, `µg/m³`, `mg/m3` und `mg/m³`; Milligramm
werden einmal mit 1.000 multipliziert. Beide Schreibweisen des PM2,5-Felds
werden unterstützt. Widersprüchliche Werte oder Metadaten unter den beiden
Namen machen den Messwert nicht verfügbar.

Die Temperatur akzeptiert `C`, `degC`, `Celsius`, `°C`, `ºC`, `degF`, `°F`,
`ºF` und `Fahrenheit`, auch in anderer Groß-/Kleinschreibung (`celsius`); ein
bloßes `F` bleibt unbekannt. Die gewählte Anzeigeeinheit übernimmt Home
Assistant. Die eigene Schutzgrenze für die Raumtemperatur ist -50..70 °C.
Luftfeuchtigkeit und Filterprozentwert bleiben innerhalb von 0..100. Die
Filter-Metadaten dürfen die Einheit weglassen, weil die Bedeutung des Felds als
Prozentwert unabhängig belegt ist; eine widersprechende Einheit in Stunden oder
Tagen wird abgelehnt. Luftqualität und TVOC brauchen keine deklarierte Einheit.
Eine unbekannte physikalische TVOC-Einheit wird nicht stillschweigend
verworfen. Fehlerhafte, fehlende, nicht endliche und außerhalb der Grenzen
liegende Werte bleiben nicht verfügbar, statt zu null zu werden. Die
Filterrestlebensdauer nutzt Messwertstatistiken, nie einen aufsummierenden
Zähler oder ein vorhergesagtes Enddatum.

### Aktualität, Schreibzugriffe und Diagnose

Metadaten-, Zustands- und Sensormeldungen nutzen die gemeinsame Verbindung.
Neue Metadaten können während des Betriebs optionale Entitäten hinzufügen.
Bestehende Identitäten überstehen fehlende Fähigkeiten, Wiederverbindungen und
Neuladen, einschließlich eigener Namen und Deaktivierungen. Der Online-Status
stammt aus der neuesten Informationsmeldung (siehe [Grundlage der
Verbindung](bacon-connection.md)). Gemeldete Zustandsfelder verfallen nach 15
Minuten, Sensorfelder nach einer Stunde; alte, doppelte und gespeicherte
(retained) Sensormeldungen frischen keine Messwerte auf. Die Hüllen der
Sensormeldungen enthalten Einträge mit Zeitstempel; der neueste Eintrag ergänzt
die vorhandene Messung um seine Felder ohne Nullwerte. Ausgelassene Felder
behalten ihr eigenes Alter und verfallen unabhängig. Ein Wechsel des Modells
oder der Verbindung verhindert, dass Felder des vorherigen Geräts oder der
vorherigen Verbindung weiterverwendet werden.

Jeder Schreibzugriff liest den Zustand frisch unter der Gerätesperre und prüft
genaues Modell, aktuelle Metadaten, Rechte, Optionen und Grenzen erneut. Nur
die angeforderten Felder werden gesendet. Ein neuerer, passender gemeldeter
Zustand bestätigt das Ergebnis. Eine reine Annahme des gewünschten Zustands,
Ablehnung, Abbruch, Zeitüberschreitung und Verbindungsabbruch lösen nie eine
Wiederholung aus. Eine Unsicherheit deaktiviert die Zustands-Bedienelemente,
bis ein folgendes Lesen sie auflöst; unabhängige frische Sensormessungen
bleiben nutzbar. Die Übertragung hat kein belegtes Compare-and-Swap-Token,
deshalb belegt das Erreichen des Zielzustands nicht, dass eine gleichzeitige
fremde Änderung desselben Felds ausgeschlossen ist.

Die Diagnose enthält zusammengefasste Zähler `air_purifiers` je bekannter
Familie: erkannte Geräte, aktuelle Metadaten und aktuelle Sensordatenströme. Sie
stellt keine Anfragen und enthält keine rohen Modellbezeichnungen, IDs,
Messwerte, Einstellungen oder Namen. Diese Zähler beschreiben den Datenempfang,
nicht das Entitätsregister von Home Assistant.

### Prüfung und offene Geräteprüfungen

Die Testdaten `air_1001i` und `air_6001i` sind ausdrücklich synthetisch. Ihre
grundlegenden und erweiterten Fähigkeiten sind Testeingaben, keine
Beobachtungen dieser Handelsmodelle. Die Tests prüfen alle sieben Zuordnungen
der Familien und ihre Filterschwellen, einzelne Metadaten, Einheiten und
Aliasse, ungültige Werte, späte Erkennung, wechselnde Rechte und Grenzen,
Nebenläufigkeit, verlorene Bestätigungen und Wiederverbindungen. Native Dienste
in Home Assistant prüfen Lüfter, Zahl, Schalter und Auswahl auf Deutsch und
Englisch, die Übersetzungen und den Fortbestand im Register. Beide Profile
nutzen außerdem den echten aiomqtt-Codec für MQTT 5 gegen einen lokalen
WebSocket-Broker.

Das Konto, das ich bei der Entwicklung geprüft habe, enthielt keine solchen
Geräte, und ich habe diese Unterstützung nicht selbst an einem echten
Luftreiniger betrieben. Für jede Familie müssen Erkennung, tatsächliche
Fähigkeiten, Einheiten, Meldehäufigkeit, angezeigte Werte und die Wirkung
ihrer Bedienelemente noch bestätigt werden. Die Unterstützung ist Teil der
Integration.
