<!-- site:en -->

# Additional cloud water heaters

I added support in v0.8.2-beta.6 for two separately identified Bacon water
heater families. This builds on the [account connection](bacon-connection.md).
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
  `ºC`, `Celsius`, also in another letter case). Values are Celsius
  degrees without a scaling factor; since 0.9.3-beta.8 the current
  temperature may also come with decimals (48.5), targets stay whole degrees. Home Assistant handles Fahrenheit;
  the displayed step is converted as an interval too.
- Targets require integer minimum and maximum metadata. An omitted step means
  one degree, as defined by the integer metadata contract. The minimum anchors
  the step grid. A target set in Celsius is never rounded to fit. Home
  Assistant converts a target set in Fahrenheit into Celsius, which rarely
  lies on the grid; since 0.9.3-beta.7 the nearest step counted from the
  minimum is written instead.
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

I checked this again for 0.9.2-beta.3: these water heaters accept commands only
for operation mode, target temperature, power on/off, card title and history
export. Holiday, thermal disinfection and boost exist as status only, without a
command, field value or confirmation field to send. I therefore do not offer
holiday, boost or disinfection controls; I will add them if a device shows a
complete command.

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
device. Whether the service offers months for water heaters is not known; if it refuses them, only the days are imported.

## Writes and diagnostics

Each write reads state under the existing device lock and rechecks the family,
current metadata, rights, options, limits and connectivity. Pending desired
changes block another command. Only a newer matching reported state confirms
the operation. Timeout, rejection, disconnect or ambiguous results do not
trigger a replay. The central entity becomes unavailable after an unconfirmed
write until a regular state read resolves uncertainty.

Schema 22 adds counts of identified Midea/RWH devices and devices with current
metadata or sensor streams. It exports no temperatures, options, names, model
strings, device identifiers or raw messages. These counts describe received
data, not the HA entity registry. Diagnostics make no additional requests.

## Validation and remaining device checks

I tested synthetic responses for both families, malformed and changing
metadata, independent freshness, ordering, wrong-family commands, confirmed
and unconfirmed writes, HA services, DE/EN translations, Fahrenheit,
reconnection and registry continuity. MQTT tests use the real aiomqtt codec
against a local WebSocket broker and verify the outgoing family commands.

The actual account had no Bacon devices during the P08 connection check.
There is no physical-device validation for either family. In particular,
the observed type prefixes, actual metadata units/limits, live-message
frequency, displayed temperatures and physical write effects still need
confirmation on each family. No real device settings were changed for P09.

<!-- site:de -->

## Deutsch

Ich habe Midea- und RWH-Warmwassergeräte in v0.8.2-beta.6 ergänzt. Jede Familie wird
anhand des gemeldeten Gerätetyps erkannt und erhält ihre eigenen Betriebsarten.
Diese Geräteanbindung verändert keine vorhandenen PointT-Warmwasserkreise
oder WDDW2-Geräte.

Eine zentrale Warmwasserentität zeigt gültige Ist- und Solltemperaturen sowie
die Betriebsart. Nur tatsächlich angebotene bekannte Optionen und ausdrücklich
beschreibbare Felder lassen sich ändern. Temperaturen benötigen eine passende
Celsius-Einheit und die gemeldeten Grenzen. Die Schrittweite wird geprüft;
eine fehlende Schrittweite bedeutet laut Metadatenvertrag ein Grad.
Ein gemeldetes `setTempMax` kann die Obergrenze zusätzlich einschränken.
Die eigene Schutzgrenze 0..100 °C ist keine Herstellerangabe. Seit 0.9.3-beta.8
zählt eine Isttemperatur mit Nachkommastellen (48,5) wie eine ganze. Fehlerhafte
oder fehlende Werte bleiben unbekannt. Auch Fahrenheit und dessen Schrittweite
sind berücksichtigt: Ein in °F gesetztes Ziel rechnet Home Assistant in °C
um; seit 0.9.3-beta.7 schreibe ich dann den nächsten Schritt ab dem Minimum.
Ein in °C gesetztes Ziel zwischen zwei Schritten wird weiter abgelehnt.

Energiesparen, Standardbetrieb, Desinfektion, Urlaub und die beiden Heizstäbe
erhalten bei passender Metadatendeklaration eigene Statusanzeigen.
Urlaubsplanung, Boost sowie das Starten oder Abbrechen der Desinfektion und
deren Temperatureinstellung bleiben offen. Dafür fehlt ein vollständig
belegter Bedienablauf im geprüften Warmwasservertrag.

Ich habe das für 0.9.2-beta.3 erneut geprüft: Diese Warmwassergeräte nehmen
Befehle nur für Betriebsart, Zieltemperatur, Ein/Aus, Kartentitel und
Verlaufsexport an. Urlaub, thermische Desinfektion und Boost gibt es nur als
Status, ohne Befehl, Feldwert oder
Bestätigungsfeld zum Senden. Deshalb biete ich keine Urlaubs-, Boost- oder
Desinfektionssteuerung an; ich ergänze sie, sobald ein Gerät einen
vollständigen Befehl zeigt.

Ich prüfe vor jedem Befehl erneut den aktuellen Zustand und die erlaubten
Einstellungen. Temperatur und Betriebsart werden einzeln geändert; kombinierte
Anfragen werden vor dem Schreiben verständlich abgewiesen. Erst der neuere gemeldete Gerätezustand bestätigt eine Änderung.
Ein unklarer Ausgang führt zu keiner automatischen Wiederholung. Veraltete
Messwerte, gespeicherte Sensormeldungen und fehlende Angaben werden nicht als
frischer Zustand dargestellt. Nach einem Wiederverbinden der Integration
bleiben die letzten Werte innerhalb ihrer Altersgrenzen sichtbar; nach einer
Geräteentfernung oder einem erneut hinzugefügten Gerät müssen die benötigten
Daten erneut eintreffen. Namen, IDs und deaktivierte Entitäten bleiben erhalten.

Den Energieverbrauch je Tag übernehme ich vom Verlaufsdienst der Region des
Kontos als Langzeitstatistik von Home Assistant, je Warmwassergerät eine
(Heat Pump Water Heater: Strom, Hot Water Series: Energieverbrauch). Das sind
keine Entitäten; sie erscheinen in Statistik-Diagrammen und lassen sich im
Energie-Dashboard auswählen. Es gelten dieselben Regeln wie bei den
[Klimageräten](bacon-air-conditioners.md) (400 Tage, ältere Monate am
Monatsersten, Neuberechnung der letzten 31 Tage, höchstens 8 Anfragen je
Durchlauf, Stopp bei Ablehnung durch den Dienst). Ob der Dienst Monatswerte für
Warmwassergeräte liefert, ist nicht bekannt; lehnt er sie ab, kommen nur die
Tage. Die Mengen werden als kWh angenommen; erwartet, an keinem echten Gerät
getestet.

Diagnose-Schema 22 ergänzt nur Familien- und Aktualitätszähler ohne
Anlagenwerte, Gerätekennungen oder zusätzliche Anfragen.

Ich habe beide Familien mit synthetischen Daten, den echten
Home-Assistant-Plattformen und einem lokalen MQTT-Testserver geprüft.
Geräteprüfungen stehen für beide Familien aus. Das beim
vorherigen Verbindungstest genutzte Konto meldete keine entsprechenden Geräte. Die tatsächlichen
Metadaten, Meldeintervalle, Temperaturen und Schreibwirkungen müssen noch an
realen Geräten bestätigt werden.
