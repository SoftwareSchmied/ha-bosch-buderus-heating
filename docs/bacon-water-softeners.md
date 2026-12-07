<!-- site:en -->

# Additional cloud water softeners

I added read-only support for the water softeners of the additional cloud
through the existing [account connection](bacon-connection.md). Each selected,
identified device gets the readings below. There are no controls: holiday mode,
a regeneration or the salt alert cannot be changed from Home Assistant. Expected,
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
| Low salt | derived | On when the salt level is at or below the salt alert threshold, both compared as whole percent; without a valid reported threshold 20 % is assumed, as for the softeners of the other cloud (since 0.9.3-beta.7); unknown without a valid salt level |
| Available soft water | `availableWater` (measured value) | Volume in L or m³ |
| Water flow | `waterFlow` (measured value) | Flow in L/min, L/h or m³/h |
| Total water use | `totalWaterConsumption` (measured value) | Water volume in L or m³ with the state class `total` (since 0.9.3-beta.8), so it can be chosen as water in the Energy dashboard; not `total_increasing`: how the total resets is not known, so a lower value counts as a correction |
| Days until regeneration | `daysUntilRegeneration` (measured value) | Duration in days |
| Regeneration phase | `regenerationPhase` (measured value) | One of `normal`, `refill`, `brine_preparation`, `brine_draw`, `backwash`, `rinse`, `end`, in any case; the options are those the device declares |
| Regeneration progress | `regenerationProgress` (measured value) | % from 0 to 100 |
| Regeneration end | `regenerationEndTimestamp` (measured value) | Time, from seconds since 1970; 0 or an implausible value is unknown |
| Holiday mode | `holidayEnabled` (reported state) | On or off |
| Salt alert threshold (diagnostic) | `lowSaltAlarmLevel` (reported state) | % from 0 to 100 |
| Regeneration time of day (diagnostic) | `regenerationTimeOfDay` (reported state) | The number with the unit the device declares, not converted |
| Days until scheduled regeneration (diagnostic) | `daysUntilSingleRegeneration` (reported state) | Duration in days |
| Regeneration (raw value) (diagnostic, disabled) | `regenerationEnabled` (reported state) | The value as sent (`true`, `false` or a number) |

What `regenerationEnabled` stands for (automatic regeneration switched on, or a
regeneration that was started) is not established. Its entity therefore has a
neutral name, no device class and is disabled by default.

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

Ich habe die Wasserenthärter der zusätzlichen Cloud nur lesend ergänzt, über die
bestehende [Kontoverbindung](bacon-connection.md). Jedes ausgewählte und
erkannte Gerät erhält die oben aufgeführten Werte: Salzfüllstand, Salzvorrat
niedrig, verfügbares Weichwasser, Wasserdurchfluss, gesamter Wasserverbrauch,
Tage bis zur Regeneration, Regenerationsphase, Regenerationsfortschritt, Ende der
Regeneration und Urlaubsmodus, als Diagnose die Salz-Warnschwelle, die Uhrzeit der
Regeneration und die Tage bis zur geplanten Regeneration. Der gesamte
Wasserverbrauch hat seit 0.9.3-beta.8 die Zustandsklasse `total` und lässt sich
im Energie-Dashboard als Wasser auswählen; nicht `total_increasing`, weil nicht
bekannt ist, wie der Zähler zurückgesetzt wird. Es gibt keine
Bedienung: Urlaubsmodus, Regeneration und Salzalarm lassen sich nicht aus Home
Assistant ändern. Erwartet, an keinem echten Gerät getestet.

Erkannt werden die Gerätetypen Aqua 4000 S, 5000 S und 8000 S, Logawater 400, 500
und 800i sowie Water Softener Series an den Präfixen der Tabelle oben; ein
eigener Gerätename zählt nicht. Der Enthärter am Gateway (zum Beispiel ein WE800i
über PointT) ist ein anderer Weg mit eigener Seite. Ist ein Gerät an beiden
Stellen ausgewählt, kann es doppelt erscheinen, da es keine gemeinsame Kennung
gibt.

„Salzvorrat niedrig“ ist an, wenn der Salzfüllstand höchstens die
Salz-Warnschwelle erreicht (beide als ganze Prozent verglichen); ohne gültige
Schwelle werden seit 0.9.3-beta.7 20 % angenommen, wie bei den Enthärtern der
anderen Cloud; ohne gültigen Salzfüllstand bleibt der Wert unbekannt. Was
`regenerationEnabled` bedeutet (automatische Regeneration eingeschaltet oder
ausgelöste Regeneration), ist offen. Die Entität heißt deshalb neutral
„Regeneration (Rohwert)“, hat keine Geräteklasse und ist standardmäßig
deaktiviert.

Eine Entität entsteht nur für ein Feld, das das Gerät in seinen Metadaten
meldet, ein später gemeldetes Feld ohne Neustart. Einheiten kommen aus den
Metadaten; eine fehlende Einheit ergibt eine reine Zahl, eine andere wird
unverändert ohne Geräteklasse gezeigt, nichts wird umgerechnet. Ungültige Werte
(falsche Einheit bei Prozentwerten, außerhalb der gemeldeten Grenzen, negativ,
als Text, als Wahrheitswert, nicht endlich) bleiben unbekannt, nie 0; eine
unbekannte Phase ebenso, sie wird in der Diagnose gezählt. Die Diagnose
`water_softeners` enthält nur Zähler, keine Werte, Kennungen oder Namen. Die
Tests verwenden zwei synthetische Profile; Bedeutungen, Einheiten und
Meldehäufigkeit müssen an einem echten Gerät noch bestätigt werden.
