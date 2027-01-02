<!-- site:en -->

# Additional cloud water heaters

The integration supports two separately identified Bacon water heater
families. This builds on the [account connection](bacon-connection.md).
It does not change PointT DHW circuits or WDDW2 devices.

## Supported scope

Each selected, identified device receives one native Home Assistant
`water_heater` entity. It shows current temperature, target temperature and
operation mode when valid data is available. The same entity provides the
supported target and mode controls. There are no duplicate number/select
controls.

| Family | Case-sensitive appliance type prefixes | Known operation codes |
| --- | --- | --- |
| Midea | `Hot Water Series`, `dhw_midea_unknown_v2` | `eHeater`, `economy`, `hybrid`, `smart` |
| RWH | `Heat Pump Water Heater`, `dhw_heatpump`, `hpwh_vw_v1`, `hpwh_fs_lpp_v1`, `hpwh_fs_mpp_v1` | `comfort`, `dual`, `eco` |

The prefixes classify the reported appliance type, not its user-defined title.
Only known modes present in this device's `opMode.enum` are offered.
Unknown codes do not become write options. A missing power state is unknown,
not off. The HA states and service values are stable:

| HA service value | English | Deutsch | Wire effect |
| --- | --- | --- | --- |
| `off` | Off | Aus | `powerEnabled=false` only |
| `electric` | Electric heater | Elektroheizung | Midea `opMode=eHeater` |
| `economy` | Economy | Sparbetrieb | Midea `opMode=economy` |
| `hybrid` | Hybrid | Hybrid | Midea `opMode=hybrid` |
| `smart` | Smart | Smart | Midea `opMode=smart` |
| `comfort` | Comfort | Komfort | RWH `opMode=comfort` |
| `dual` | Dual | Dual | RWH `opMode=dual` |
| `eco` | Eco | Eco | RWH `opMode=eco` |

Every non-off operation also sets `powerEnabled=true`. Temperature changes
write only `tempSetpoint`. Combined temperature/mode service requests are
rejected before writing; use the separate services so each change is confirmed.
Both controls require explicit `ro=false` for
every changed field. An omitted `ro` is read-only.

## Readings, limits and freshness

- State comes from `state.reported`; current temperature and six status flags
  come from `topics/sensor`. Desired state is never displayed as confirmed.
- Metadata comes from `shadows.state` and `topics.sensor` in `topics/meta`.
  Temperature units must be a spelling of degrees Celsius (`C`, `degC`, `°C`,
  `ºC`, `Celsius`, also in another letter case). Values are Celsius degrees
  without a scaling factor; the current temperature may also come with decimals
  (48.5), targets stay whole degrees. Home Assistant handles Fahrenheit; the
  displayed step is converted as an interval too.
- Targets require integer minimum and maximum metadata. An omitted step means
  one degree, as defined by the integer metadata contract. The minimum anchors
  the step grid. A target set in Celsius is never rounded to fit. Home
  Assistant converts a target set in Fahrenheit into Celsius, which rarely
  lies on the grid; the nearest step counted from the minimum is written
  instead.
- A reported `setTempMax` can only reduce the permitted maximum. Invalid
  limits disable the target control. The local 0..100 °C guard rejects
  implausible temperatures and common integer error patterns; it is not a
  claim about manufacturer limits or a list of all possible error sentinels.
- Missing, null, malformed and incompatible fields stay unknown. Missing
  status flags are never treated as false.
- Online status comes from the newest device-information message (see
  [the connection foundation](bacon-connection.md)); an explicit offline
  message applies immediately. Reported
  state fields expire after 15 minutes, sensor fields independently after one
  hour. Sensor timestamps establish
  order only; their epoch unit is not assumed. Duplicate, older and retained
  sensor messages cannot refresh a measurement.
- Retained metadata may describe the current subscription's capabilities.
  It cannot establish connectivity or fresh measurements. After a reconnect
  of the integration, earlier state and sensor fields stay visible within
  their own age limits; after a membership loss or a re-added device, all
  required streams must be received again. Changing the reported model
  discards the former model's cached state, metadata and sensor data.

The six optional read-only indicators are energy saving, standard mode,
thermal disinfection, holiday mode, upper electric heater and lower electric
heater. Each is created only when its field is declared in sensor metadata.
Later capabilities are added without restarting. Existing entities retain
their identity when capabilities disappear and recover.

I have not added holiday scheduling, boost, disinfection start/cancel or
disinfection-temperature controls. The inspected DHW command contract covers
operation mode and target temperature; these additional actions need their
own complete command and lifecycle evidence. A status indicator is not a
promise that the corresponding action can be started from Home Assistant.

I checked this again: these water heaters accept commands only
for operation mode, target temperature, power on/off, card title and history
export. Holiday, thermal disinfection and boost exist as status only, without a
command, field value or confirmation field to send. I therefore do not offer
holiday, boost or disinfection controls; I will add them if a device shows a
complete command.

Further reported fields are shown read only, each once the device declares it
in its state metadata (expected, untested on a real device):

| Entity | State field | Shown as |
| --- | --- | --- |
| Holiday start, Holiday end | `vacationOnTimestamp`, `vacationOffTimestamp` | Time from seconds since 1970; 0 or a time outside 2000 to 2100 is none |
| Boost (running) | `boostFunction` | On or off (boolean, 0/1, `true`/`false`, `on`/`off`) |
| Manual thermal disinfection (diagnostic, disabled) | `manualThermalDisinfectionEnabled` | On or off |
| Thermal disinfection temperature (diagnostic, disabled) | `thermalDisinfectionTemp` | °C; a missing unit counts as Celsius, another unit stays unknown, within the 0..100 °C guard and the declared limits |

The fault sensor and the version fields are described with the
[connection](bacon-connection.md#information-fields).

## Daily statistics (expected, untested on a real device)

The electricity use per day is imported from the history service of the
account's region as long-term statistics of Home Assistant, one per water heater (Heat Pump Water Heater: electricity, Hot Water Series: energy use). They are
no entities: they appear in statistics graphs (day, week, month) and can be
added to the Energy dashboard (unit kWh, with a sum). The name is the device
name followed by the kind, for example *Appliance (…) Electricity hot water (kWh expected)*.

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
  over several cycles. A month query with more pages than
  that goes on in the next cycle with the token of its next page (kept over a
  restart); if the service no longer takes that token, the query starts once
  from its first page again, after the months already read. Requests share the
  sign-in token and the request slot with the other requests of the account,
  and the pause after a rate limit with the other requests of this cloud.
- If the service answers 403, 404, 405, a second 401 or a schema error to the
  query (for example a validation error), the import of that device stops
  until the next start and is logged once; other devices go on. Other
  failures, also any other error answer, wait an hour.
- The import runs while the device is selected and assigned to the account,
  also while it is offline (the values are kept in the cloud). Where it stands
  is stored privately and removed with the entry; an empty state continues
  from the rows already recorded, so no sum runs backwards.
- The service groups days with the time zone offset of the moment of the
  request; around a change of summer time a day may be grouped an hour off.
  After a change of the Home Assistant time zone
  the days already written stay as they are.

The amounts are taken as kWh; this is expected and not confirmed on a real
device. Whether the service offers months for water heaters is not known; if it refuses them, only the days are imported.

## Writes and diagnostics

Each write reads state under the existing device lock and rechecks the family,
current metadata, rights, options, limits and connectivity. Pending desired
changes block another command. Only a newer matching reported state confirms
the operation. Timeout, rejection, disconnect or ambiguous results do not
trigger a replay. The central entity becomes unavailable after an unconfirmed
write until a regular state read resolves uncertainty.

The diagnostics contain counts of identified Midea/RWH devices and devices with
current metadata or sensor streams. They export no temperatures, options, names,
model strings, device identifiers or raw messages. These counts describe
received data, not the HA entity registry. Diagnostics make no additional
requests.

## Validation and remaining device checks

I tested synthetic responses for both families, malformed and changing
metadata, independent freshness, ordering, wrong-family commands, confirmed
and unconfirmed writes, HA services, DE/EN translations, Fahrenheit,
reconnection and registry continuity. MQTT tests use the real aiomqtt codec
against a local WebSocket broker and verify the outgoing family commands.

The account I used had no Bacon devices during the connection check.
There is no physical-device validation for either family. In particular,
the observed type prefixes, actual metadata units/limits, live-message
frequency, displayed temperatures and physical write effects still need
confirmation on each family. I changed no settings on real devices.

<!-- site:de -->

## Deutsch

Die Integration unterstützt zwei getrennt erkannte Familien von
Bacon-Warmwassergeräten. Sie baut auf der
[Kontoverbindung](bacon-connection.md) auf. PointT-Warmwasserkreise und
WDDW2-Geräte bleiben davon unverändert.

### Unterstützter Umfang

Jedes ausgewählte, erkannte Gerät erhält eine native `water_heater`-Entität in
Home Assistant. Sie zeigt Isttemperatur, Solltemperatur und Betriebsart, sobald
gültige Daten vorliegen. Dieselbe Entität bietet die unterstützten
Bedienelemente für Sollwert und Betriebsart. Doppelte Zahlen- oder
Auswahlelemente gibt es nicht.

| Familie | Präfixe des Gerätetyps (Groß-/Kleinschreibung beachtet) | Bekannte Betriebsart-Codes |
| --- | --- | --- |
| Midea | `Hot Water Series`, `dhw_midea_unknown_v2` | `eHeater`, `economy`, `hybrid`, `smart` |
| RWH | `Heat Pump Water Heater`, `dhw_heatpump`, `hpwh_vw_v1`, `hpwh_fs_lpp_v1`, `hpwh_fs_mpp_v1` | `comfort`, `dual`, `eco` |

Die Präfixe ordnen den gemeldeten Gerätetyp ein, nicht den selbst vergebenen
Titel. Angeboten werden nur bekannte Betriebsarten, die in `opMode.enum` dieses
Geräts stehen. Unbekannte Codes werden keine Schreiboptionen. Ein fehlender
Einschaltzustand ist unbekannt, nicht aus. Die Zustände in Home Assistant und
die Werte für Dienstaufrufe sind fest:

| Wert im Dienstaufruf | Englisch | Deutsch | Wirkung am Gerät |
| --- | --- | --- | --- |
| `off` | Off | Aus | nur `powerEnabled=false` |
| `electric` | Electric heater | Elektroheizung | Midea `opMode=eHeater` |
| `economy` | Economy | Sparbetrieb | Midea `opMode=economy` |
| `hybrid` | Hybrid | Hybrid | Midea `opMode=hybrid` |
| `smart` | Smart | Smart | Midea `opMode=smart` |
| `comfort` | Comfort | Komfort | RWH `opMode=comfort` |
| `dual` | Dual | Dual | RWH `opMode=dual` |
| `eco` | Eco | Eco | RWH `opMode=eco` |

Jede Betriebsart außer Aus setzt zusätzlich `powerEnabled=true`.
Temperaturänderungen schreiben nur `tempSetpoint`. Dienstaufrufe, die
Temperatur und Betriebsart zugleich ändern, werden vor dem Schreiben
verständlich abgewiesen; verwende die getrennten Dienste, damit jede Änderung
bestätigt wird. Beide Bedienelemente verlangen für jedes geänderte Feld
ausdrücklich `ro=false`. Ein fehlendes `ro` gilt als schreibgeschützt.

### Messwerte, Grenzen und Aktualität

- Der Zustand stammt aus `state.reported`; Isttemperatur und sechs
  Statusanzeigen stammen aus `topics/sensor`. Ein gewünschter Zustand wird nie
  als bestätigt angezeigt.
- Die Metadaten stammen aus `shadows.state` und `topics.sensor` in
  `topics/meta`. Temperatureinheiten müssen eine Schreibweise von Grad Celsius
  sein (`C`, `degC`, `°C`, `ºC`, `Celsius`, auch in anderer
  Groß-/Kleinschreibung). Die Werte sind Grad Celsius ohne Skalierungsfaktor;
  die Isttemperatur darf auch Nachkommastellen haben (48,5),
  Sollwerte bleiben ganze Grad. Fahrenheit übernimmt Home Assistant; die
  angezeigte Schrittweite wird dabei ebenfalls als Intervall umgerechnet.
- Sollwerte brauchen ganzzahlige Metadaten für Minimum und Maximum. Eine
  fehlende Schrittweite bedeutet laut Metadatenvertrag für Ganzzahlen ein Grad.
  Das Minimum ist der Ausgangspunkt des Schrittrasters. Ein in Celsius
  gesetzter Sollwert wird nie passend gerundet; liegt er zwischen zwei
  Schritten, wird er abgelehnt. Ein in Fahrenheit gesetzter Sollwert wird von
  Home Assistant in Celsius umgerechnet und liegt dann selten auf dem Raster;
  dann schreibe ich stattdessen den nächsten Schritt, gezählt ab dem Minimum.
- Ein gemeldetes `setTempMax` kann die erlaubte Obergrenze nur verringern.
  Ungültige Grenzen deaktivieren das Sollwert-Bedienelement. Die eigene
  Schutzgrenze 0..100 °C weist unplausible Temperaturen und übliche ganzzahlige
  Fehlermuster ab; sie ist weder eine Herstellerangabe noch eine Liste aller
  möglichen Fehlerwerte.
- Fehlende, leere (null), fehlerhafte und unpassende Felder bleiben unbekannt.
  Fehlende Statusanzeigen gelten nie als falsch.
- Der Online-Status stammt aus der neuesten Geräteinformationsmeldung (siehe
  [Grundlage der Verbindung](bacon-connection.md)); eine ausdrückliche
  Offline-Meldung gilt sofort. Gemeldete Zustandsfelder verfallen nach 15
  Minuten, Sensorfelder unabhängig davon nach einer Stunde. Zeitstempel der
  Sensormeldungen legen nur die Reihenfolge fest; ihre Zeiteinheit wird nicht
  angenommen. Doppelte, ältere und gespeicherte (retained) Sensormeldungen
  können keinen Messwert auffrischen.
- Gespeicherte (retained) Metadaten dürfen die Fähigkeiten des aktuellen
  Abonnements beschreiben. Sie belegen aber weder eine Verbindung noch frische
  Messwerte. Nach einem Wiederverbinden der Integration bleiben frühere
  Zustands- und Sensorfelder innerhalb ihrer eigenen Altersgrenzen sichtbar;
  nach dem Verlust der Gerätezuordnung oder einem erneut hinzugefügten Gerät
  müssen alle benötigten Datenströme erneut eintreffen. Ändert sich das
  gemeldete Modell, werden zwischengespeicherter Zustand, Metadaten und
  Sensordaten des bisherigen Modells verworfen.

Die sechs optionalen, nur lesbaren Statusanzeigen sind Energiesparbetrieb,
Standardbetrieb, thermische Desinfektion, Urlaubsmodus, oberer Elektroheizstab
und unterer Elektroheizstab. Jede wird nur angelegt, wenn ihr Feld in den
Sensormetadaten deklariert ist. Später gemeldete Fähigkeiten kommen ohne
Neustart hinzu. Bestehende Entitäten behalten ihre Identität, wenn Fähigkeiten
verschwinden und wiederkommen.

Urlaubsplanung, Boost, das Starten oder Abbrechen der Desinfektion und die
Einstellung der Desinfektionstemperatur habe ich nicht ergänzt. Der geprüfte
Befehlsvertrag für Warmwasser umfasst Betriebsart und Solltemperatur; diese
weiteren Aktionen brauchen einen eigenen, vollständigen Nachweis für Befehl und
Ablauf. Eine Statusanzeige ist kein Versprechen, dass sich die zugehörige
Aktion aus Home Assistant starten lässt.

Ich habe das erneut geprüft: Diese Warmwassergeräte nehmen
Befehle nur für Betriebsart, Solltemperatur, Ein/Aus, Kartentitel und
Verlaufsexport an. Urlaub, thermische Desinfektion und Boost gibt es nur als
Status, ohne Befehl, Feldwert oder Bestätigungsfeld zum Senden. Deshalb biete
ich keine Urlaubs-, Boost- oder Desinfektionssteuerung an; ich ergänze sie,
sobald ein Gerät einen vollständigen Befehl zeigt.

Weitere gemeldete Felder werden nur lesend gezeigt, jedes, sobald das Gerät es
in seinen Zustandsmetadaten deklariert (erwartet, an keinem echten Gerät
getestet):

| Entität | Zustandsfeld | Anzeige |
| --- | --- | --- |
| Urlaubsbeginn, Urlaubsende | `vacationOnTimestamp`, `vacationOffTimestamp` | Zeitpunkt aus Sekunden seit 1970; 0 oder ein Zeitpunkt außerhalb 2000 bis 2100 ist keiner |
| Boost (läuft) | `boostFunction` | An oder aus (Wahrheitswert, 0/1, `true`/`false`, `on`/`off`) |
| Manuelle thermische Desinfektion (Diagnose, deaktiviert) | `manualThermalDisinfectionEnabled` | An oder aus |
| Temperatur der thermischen Desinfektion (Diagnose, deaktiviert) | `thermalDisinfectionTemp` | °C; eine fehlende Einheit gilt als Celsius, eine andere Einheit bleibt unbekannt, innerhalb des Schutzbereichs 0..100 °C und der deklarierten Grenzen |

Störungssensor und Versionsfelder sind bei der
[Verbindung](bacon-connection.md#information-fields) beschrieben.

### Tagesstatistiken (erwartet, an keinem echten Gerät getestet)

Den Stromverbrauch je Tag übernehme ich vom Verlaufsdienst der Region des
Kontos als Langzeitstatistik von Home Assistant, je Warmwassergerät eine (Heat
Pump Water Heater: Strom, Hot Water Series: Energieverbrauch). Das sind keine
Entitäten: Sie erscheinen in Statistik-Diagrammen (Tag, Woche, Monat) und
lassen sich zum Energie-Dashboard hinzufügen (Einheit kWh, mit Summe). Der Name
besteht aus dem Gerätenamen und der Art, zum Beispiel *Gerät (…) Strom
Warmwasser (kWh erwartet)*.

- Eine Zeile je abgeschlossenem Tag um lokale Mitternacht, mit dem Tageswert
  als Zustand und der laufenden Summe als Summe. Der heutige Tag wird nie
  geschrieben.
- Der erste Import reicht 400 Tage zurück, ab dem ersten Tag dieses Monats.
  Ältere Monate kommen einmalig als je eine Zeile an ihrem ersten Tag, vor den
  Tagen, in derselben Statistik; ein Monat hat nie beides.
- Eine Statistik beginnt mit ihrem ersten Wert über null, Betriebsarten, die
  nie genutzt werden, erhalten also keine.
- Die letzten 31 Tage werden in jedem Durchlauf erneut gelesen; ein Tag, der
  sich später in der Cloud geändert hat, wird ersetzt, und die folgenden Summen
  ziehen nach.
- Ein Wert, der fehlt, negativ ist, keine Zahl ist oder über 1.000 kWh pro Tag
  (31.000 pro Monat) liegt, wird weggelassen, nie als 0 übernommen und in der
  Diagnose gezählt.
- Last: der erste Durchlauf 15 Minuten nach dem Start, danach alle 3 Stunden,
  höchstens 8 Anfragen je Gerät und Durchlauf (Monate eingeschlossen); ein
  erster Import verteilt sich auf mehrere Durchläufe. Eine Monatsabfrage mit
  mehr Seiten als das setzt im nächsten Durchlauf mit dem Token ihrer nächsten
  Seite fort (auch über einen Neustart hinweg); nimmt der Dienst dieses Token
  nicht mehr an, beginnt die Abfrage einmal wieder bei ihrer ersten Seite, nach
  den bereits gelesenen Monaten. Die Anfragen teilen sich das Anmeldetoken und
  den Anfrageplatz mit den anderen Anfragen des Kontos und die Pause nach einem
  Anfragelimit mit den anderen Anfragen dieser Cloud.
- Antwortet der Dienst auf die Abfrage mit 403, 404, 405, einem zweiten 401
  oder einem Schemafehler (zum Beispiel einem Validierungsfehler), stoppt der
  Import dieses Geräts bis zum nächsten Start und wird einmal protokolliert;
  andere Geräte laufen weiter. Andere Fehler, auch jede andere
  Fehlerantwort, warten eine Stunde.
- Der Import läuft, solange das Gerät ausgewählt und dem Konto zugeordnet ist,
  auch während es offline ist (die Werte liegen in der Cloud). Der Stand wird
  privat gespeichert und mit dem Eintrag entfernt; ein leerer Stand setzt bei
  den bereits aufgezeichneten Zeilen fort, sodass keine Summe rückwärts läuft.
- Der Dienst gruppiert die Tage mit dem Zeitzonenversatz zum Zeitpunkt der
  Anfrage; rund um eine Sommerzeitumstellung kann ein Tag um eine Stunde
  versetzt gruppiert sein. Nach einer Änderung der Zeitzone von Home Assistant
  bleiben die bereits geschriebenen Tage, wie sie sind.

Die Mengen werden als kWh übernommen; das ist erwartet und an keinem echten
Gerät bestätigt. Ob der Dienst Monatswerte für Warmwassergeräte anbietet, ist
nicht bekannt; lehnt er sie ab, werden nur die Tage importiert.

### Schreibzugriffe und Diagnose

Jeder Schreibzugriff liest den Zustand unter der bestehenden Gerätesperre und
prüft Familie, aktuelle Metadaten, Rechte, Optionen, Grenzen und Verbindung
erneut. Ausstehende gewünschte Änderungen blockieren einen weiteren Befehl.
Erst ein neuerer, passender gemeldeter Zustand bestätigt den Vorgang.
Zeitüberschreitung, Ablehnung, Verbindungsabbruch oder ein unklares Ergebnis
lösen keine Wiederholung aus. Nach einem unbestätigten Schreibzugriff ist die
zentrale Entität nicht verfügbar, bis ein reguläres Lesen des Zustands die
Unsicherheit auflöst.

Die Diagnose enthält Zähler für erkannte Midea-/RWH-Geräte und für Geräte mit
aktuellen Metadaten oder Sensordatenströmen. Sie exportiert keine Temperaturen,
Optionen, Namen, Modellbezeichnungen, Gerätekennungen oder Rohmeldungen. Diese
Zähler beschreiben empfangene Daten, nicht das Entitätsregister von Home
Assistant. Die Diagnose stellt keine zusätzlichen Anfragen.

### Prüfung und offene Geräteprüfungen

Ich habe synthetische Antworten für beide Familien getestet, dazu fehlerhafte
und wechselnde Metadaten, unabhängige Aktualität, Reihenfolge, Befehle an die
falsche Familie, bestätigte und unbestätigte Schreibzugriffe, Dienste in Home
Assistant, deutsche und englische Übersetzungen, Fahrenheit, Wiederverbindung
und den Fortbestand im Register. Die MQTT-Tests verwenden den echten
aiomqtt-Codec gegen einen lokalen WebSocket-Broker und prüfen die ausgehenden
Befehle je Familie.

Das von mir genutzte Konto hatte bei der Verbindungsprüfung keine
Bacon-Geräte. Für keine der beiden Familien gibt es eine Prüfung an einem
echten Gerät. Insbesondere die beobachteten Typpräfixe, die tatsächlichen
Einheiten und Grenzen in den Metadaten, die Häufigkeit der Livemeldungen, die
angezeigten Temperaturen und die tatsächliche Wirkung von Schreibzugriffen
müssen für jede Familie noch bestätigt werden. Einstellungen an echten Geräten
habe ich nicht geändert.
