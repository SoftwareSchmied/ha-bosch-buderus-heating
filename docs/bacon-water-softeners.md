<!-- site:en -->

# Additional cloud water softeners

I added support for the water softeners of the additional cloud through the
existing [account connection](bacon-connection.md). Each selected, identified
device gets the readings below and, where the device declares the field
writable, the controls for holiday mode, the salt alert threshold, the days
until a scheduled regeneration and a regeneration started now. Expected,
untested on a real device.

The water softener on a gateway (for example a WE800i connected over PointT)
is a different path and keeps its own page, [water softener](water-softener.md).
A device that appears in both the gateway list and the additional cloud has no
common identifier, so it can show up twice if both are selected.

## Identification

| Appliance type | Case-sensitive `appliance.type` prefixes |
| --- | --- |
| Aqua 4000 S | `Aqua 4000 S`, `aq_4000i_v2` |
| Aqua 5000 S | `Aqua 5000 S`, `aq_5000i_v2` |
| Aqua 8000 S | `Aqua 8000 S`, `aq_8000i_v2` |
| Logawater 400 | `Logawater 400`, `we_400i_v2` |
| Logawater 500 | `Logawater 500`, `we_500i_v2` |
| Logawater 800i | `Logawater 800i`, `we_800i_v2` |
| Water Softener Series | `Water Softener Series`, `ws_midea_unknown_v2` |

A custom device name does not count; "Aqua" alone is no water softener.

## Readings

| Entity | Field | Shown as |
| --- | --- | --- |
| Salt level | `saltLevel` (measured value) | % from 0 to 100 |
| Low salt | derived | On when the salt level is at or below the salt alert threshold, both compared as whole percent; without a valid reported threshold 20 % is assumed, as for the softeners of the other cloud; unknown without a valid salt level |
| Available soft water | `availableWater` (measured value) | Volume in L or m³ |
| Water flow | `waterFlow` (measured value) | Flow in L/min, L/h or m³/h |
| Total water use | `totalWaterConsumption` (measured value) | Water volume in L or m³ with the state class `total`, so it can be chosen as water in the Energy dashboard; not `total_increasing`: how the total resets is not known, so a lower value counts as a correction |
| Days until regeneration | `daysUntilRegeneration` (measured value) | Duration in days |
| Regeneration phase | `regenerationPhase` (measured value) | One of `normal`, `refill`, `brine_preparation`, `brine_draw`, `backwash`, `rinse`, `end`, in any case; the options are those the device declares |
| Regeneration progress | `regenerationProgress` (measured value) | % from 0 to 100 |
| Regeneration end | `regenerationEndTimestamp` (measured value) | Time, from seconds since 1970; 0 or an implausible value is unknown |
| Holiday mode (state) | `holidayEnabled` (reported state) | On or off; named "(state)" while the holiday mode switch exists, the entity ID stays |
| Regeneration active | `regenerationEnabled` (reported state) | On while a regeneration runs (`true`, `"true"` or 1), off for `false`, `"false"` or 0, unknown otherwise; device class running, enabled |
| Salt alert threshold (state) (diagnostic) | `lowSaltAlarmLevel` (reported state) | % from 0 to 100; named "(state)" while the salt alert threshold number exists, the entity ID stays |
| Regeneration time of day (diagnostic) | `regenerationTimeOfDay` (reported state) | The number with the unit the device declares, not converted |
| Days until scheduled regeneration (diagnostic) | `daysUntilSingleRegeneration` (reported state) | Duration in days |
| Regeneration active (raw value) (diagnostic, disabled) | `regenerationEnabled` (reported state) | The value as sent (`true`, `false` or a number) |
| Fault, firmware | see [account connection](bacon-connection.md) | The fault binary sensor and the version and signal fields of every device |

`regenerationEnabled` is true while a regeneration runs: the binary sensor
**Regeneration active** shows it. The sensor with the raw value keeps its
unique ID and stays disabled.

## Controls

Each control is created once the device declares its field writable (`ro`
false) and reports a valid value; it sends that one field alone, from a fresh
state read, and counts as done only when the device reports the new value. A
command without that report is not sent again; the entity shows the reported
state.

| Entity | Field | Rules |
| --- | --- | --- |
| Holiday mode (switch, configuration) | `holidayEnabled` | On or off; refused while a regeneration runs |
| Salt alert threshold (number, configuration) | `lowSaltAlarmLevel` | Whole percent within the declared minimum and maximum (both needed, at most 100) and step |
| Days until scheduled regeneration (number, configuration, disabled) | `daysUntilSingleRegeneration` | Whole days within the declared minimum and maximum and step; unit `d`, `day`, `days` or none |
| Start regeneration (button, configuration, disabled) | `regenerationEnabled` | Sends `true`; refused while a regeneration runs |

Without both declared limits there is no number. A device that is offline, a
read-only field or an unknown current value gives no command.

An entity exists only for a field the device declares in its metadata; a field
declared later adds its entity without a restart. A value is shown only from
current metadata and a current measurement or reported state. Units are read
from the metadata: `%`, `L`/`l`/`liter`, `m3`/`m³`, `L/min`, `L/h`,
`m3/h`, `d`/`day`/`days` in any case. A missing unit gives a plain number;
another unit is shown as sent, without a device class; nothing is converted.
A percentage with another unit, a value outside the declared minimum and
maximum, a negative amount, a number sent as text, a boolean instead of a
number or a non-finite value stays unknown, never 0. An unknown phase code stays
unknown and is counted in the diagnostics. Offline devices are unavailable.

## Diagnostics

The block `water_softeners` of the additional cloud counts identified devices,
current metadata, current measurements and devices that send an unknown phase
code. It holds no values, identifiers or names.

## Validation

Tests use two synthetic profiles (litres and cubic metres, phase codes in two
spellings, with and without optional fields). They are test inputs, not
observations of a device. No device of this kind has been connected; field
meanings, units and message frequency still need confirmation on a real
water softener.

<!-- site:de -->

## Deutsch

Ich habe die Wasserenthärter der zusätzlichen Cloud über die bestehende
[Kontoverbindung](bacon-connection.md) ergänzt. Jedes ausgewählte, erkannte
Gerät erhält die unten aufgeführten Werte und, wo das Gerät das Feld als
schreibbar deklariert, die Bedienelemente für Urlaubsmodus, Salz-Warnschwelle,
Tage bis zur geplanten Regeneration und eine sofort gestartete Regeneration.
Erwartet, an keinem echten Gerät getestet.

Der Wasserenthärter an einem Gateway (zum Beispiel ein WE800i, der über PointT
verbunden ist) ist ein anderer Weg und hat seine eigene Seite,
[Wasserenthärter](water-softener.md). Ein Gerät, das sowohl in der
Gateway-Liste als auch in der zusätzlichen Cloud erscheint, hat keine
gemeinsame Kennung; es kann deshalb doppelt erscheinen, wenn beide ausgewählt
sind.

### Erkennung

| Gerätetyp | Präfixe von `appliance.type` (Groß-/Kleinschreibung beachtet) |
| --- | --- |
| Aqua 4000 S | `Aqua 4000 S`, `aq_4000i_v2` |
| Aqua 5000 S | `Aqua 5000 S`, `aq_5000i_v2` |
| Aqua 8000 S | `Aqua 8000 S`, `aq_8000i_v2` |
| Logawater 400 | `Logawater 400`, `we_400i_v2` |
| Logawater 500 | `Logawater 500`, `we_500i_v2` |
| Logawater 800i | `Logawater 800i`, `we_800i_v2` |
| Water Softener Series | `Water Softener Series`, `ws_midea_unknown_v2` |

Ein eigener Gerätename zählt nicht; „Aqua“ allein ist kein Wasserenthärter.

### Messwerte

| Entität | Feld | Anzeige |
| --- | --- | --- |
| Salzfüllstand | `saltLevel` (Messwert) | % von 0 bis 100 |
| Salzvorrat niedrig | abgeleitet | An, wenn der Salzfüllstand die Salz-Warnschwelle erreicht oder unterschreitet, beide als ganze Prozent verglichen; ohne gültige gemeldete Schwelle werden 20 % angenommen, wie bei den Enthärtern der anderen Cloud; unbekannt ohne gültigen Salzfüllstand |
| Verfügbares Weichwasser | `availableWater` (Messwert) | Volumen in L oder m³ |
| Wasserdurchfluss | `waterFlow` (Messwert) | Durchfluss in L/min, L/h oder m³/h |
| Gesamter Wasserverbrauch | `totalWaterConsumption` (Messwert) | Wasservolumen in L oder m³ mit der Zustandsklasse `total`, sodass es sich im Energie-Dashboard als Wasser wählen lässt; nicht `total_increasing`: Wie der Gesamtwert zurückgesetzt wird, ist nicht bekannt, deshalb zählt ein niedrigerer Wert als Korrektur |
| Tage bis zur Regeneration | `daysUntilRegeneration` (Messwert) | Dauer in Tagen |
| Regenerationsphase | `regenerationPhase` (Messwert) | Einer von `normal`, `refill`, `brine_preparation`, `brine_draw`, `backwash`, `rinse`, `end`, in beliebiger Schreibweise; angeboten werden die Optionen, die das Gerät deklariert |
| Regenerationsfortschritt | `regenerationProgress` (Messwert) | % von 0 bis 100 |
| Ende der Regeneration | `regenerationEndTimestamp` (Messwert) | Zeitpunkt, aus Sekunden seit 1970; 0 oder ein unplausibler Wert ist unbekannt |
| Urlaubsmodus (Status) | `holidayEnabled` (gemeldeter Zustand) | An oder aus; mit „(Status)“ im Namen, solange es den Schalter Urlaubsmodus gibt, die Entitäts-ID bleibt |
| Regeneration aktiv | `regenerationEnabled` (gemeldeter Zustand) | An, solange eine Regeneration läuft (`true`, `"true"` oder 1), aus bei `false`, `"false"` oder 0, sonst unbekannt; Geräteklasse „läuft“, aktiviert |
| Salz-Warnschwelle (Status) (Diagnose) | `lowSaltAlarmLevel` (gemeldeter Zustand) | % von 0 bis 100; mit „(Status)“ im Namen, solange es die Zahl Salz-Warnschwelle gibt, die Entitäts-ID bleibt |
| Uhrzeit der Regeneration (Diagnose) | `regenerationTimeOfDay` (gemeldeter Zustand) | Die Zahl mit der Einheit, die das Gerät deklariert, nicht umgerechnet |
| Tage bis zur geplanten Regeneration (Diagnose) | `daysUntilSingleRegeneration` (gemeldeter Zustand) | Dauer in Tagen |
| Regeneration aktiv (Rohwert) (Diagnose, deaktiviert) | `regenerationEnabled` (gemeldeter Zustand) | Der Wert wie gesendet (`true`, `false` oder eine Zahl) |
| Störung, Firmware | siehe [Kontoverbindung](bacon-connection.md) | Der Binärsensor für Störungen und die Versions- und Signalfelder jedes Geräts |

`regenerationEnabled` ist wahr, solange eine Regeneration läuft: Der
Binärsensor **Regeneration aktiv** zeigt das. Der Sensor mit dem Rohwert
behält seine eindeutige ID und bleibt deaktiviert.

### Bedienelemente

Jedes Bedienelement entsteht, sobald das Gerät sein Feld als schreibbar
deklariert (`ro` false) und einen gültigen Wert meldet; es sendet nur dieses
eine Feld, nach frischem Lesen des Zustands, und gilt erst als erledigt, wenn
das Gerät den neuen Wert meldet. Ein Befehl ohne diese Meldung wird nicht
erneut gesendet; die Entität zeigt den gemeldeten Zustand.

| Entität | Feld | Regeln |
| --- | --- | --- |
| Urlaubsmodus (Schalter, Konfiguration) | `holidayEnabled` | An oder aus; abgelehnt, solange eine Regeneration läuft |
| Salz-Warnschwelle (Zahl, Konfiguration) | `lowSaltAlarmLevel` | Ganze Prozent innerhalb des deklarierten Minimums und Maximums (beide nötig, höchstens 100) und der Schrittweite |
| Tage bis zur geplanten Regeneration (Zahl, Konfiguration, deaktiviert) | `daysUntilSingleRegeneration` | Ganze Tage innerhalb des deklarierten Minimums und Maximums und der Schrittweite; Einheit `d`, `day`, `days` oder keine |
| Regeneration starten (Taste, Konfiguration, deaktiviert) | `regenerationEnabled` | Sendet `true`; abgelehnt, solange eine Regeneration läuft |

Ohne beide deklarierten Grenzen gibt es keine Zahl. Ein Gerät offline, ein
nur lesbares Feld oder ein unbekannter aktueller Wert ergibt keinen Befehl.

Eine Entität gibt es nur für ein Feld, das das Gerät in seinen Metadaten
deklariert; ein später deklariertes Feld fügt seine Entität ohne Neustart
hinzu. Ein Wert wird nur aus aktuellen Metadaten und einem aktuellen Messwert
oder gemeldeten Zustand gezeigt. Einheiten werden aus den Metadaten gelesen:
`%`, `L`/`l`/`liter`, `m3`/`m³`, `L/min`, `L/h`, `m3/h`, `d`/`day`/`days` in
beliebiger Schreibweise. Eine fehlende Einheit ergibt eine reine Zahl; eine
andere Einheit wird wie gesendet gezeigt, ohne Geräteklasse; nichts wird
umgerechnet. Ein Prozentwert mit einer anderen Einheit, ein Wert außerhalb des
deklarierten Minimums und Maximums, eine negative Menge, eine als Text
gesendete Zahl, ein Wahrheitswert statt einer Zahl oder ein nicht endlicher
Wert bleibt unbekannt, nie 0. Ein unbekannter Phasencode bleibt unbekannt und
wird in der Diagnose gezählt. Offline-Geräte sind nicht verfügbar.

### Diagnose

Der Block `water_softeners` der zusätzlichen Cloud zählt erkannte Geräte,
aktuelle Metadaten, aktuelle Messwerte und Geräte, die einen unbekannten
Phasencode senden. Er enthält keine Werte, Kennungen oder Namen.

### Prüfung

Die Tests verwenden zwei synthetische Profile (Liter und Kubikmeter,
Phasencodes in zwei Schreibweisen, mit und ohne optionale Felder). Das sind
Testeingaben, keine Beobachtungen an einem Gerät. Es war noch kein Gerät dieser
Art verbunden; Bedeutung der Felder, Einheiten und Meldehäufigkeit müssen an
einem echten Wasserenthärter noch bestätigt werden.
