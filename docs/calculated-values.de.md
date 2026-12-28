<!-- site:cop -->

# Berechnete Werte

Manche Werte haben an der Anlage keinen eigenen Messwert. Die Integration
berechnet sie aus Messwerten, die sie ohnehin liest, sendet dafür keine
zusätzliche Anfrage und kennzeichnet jede dieser Entitäten mit
„(berechnet)“. Jede nennt ihre Eingänge im Attribut `derived_from`: eine
Zuordnung vom Pfad des Messwerts zu `local` oder `cloud`, dem Zugang, aus dem
der Wert kam. Ein Messwert, den der lokale Zugang anbietet, kommt von dort,
solange er aktuell ist; sonst zählt der Cloud-Messwert innerhalb seiner
Gültigkeitsgrenze. Ein abgelaufener oder fehlender Messwert wird nie
verwendet, und ein Wert, dessen Eingänge fehlen, bleibt unbekannt, statt
geschätzt zu werden.

Was geprüft ist und was nicht:

- Aktivität, `hvac_action`, die Abtau-Entitäten und die Netto-Wärmezähler
  wurden mit automatisierten Tests geprüft und mit einer Wiedergabe von
  Messwerten, die an einer echten Luft-Wasser-Wärmepumpe mit einem
  Fußbodenheizkreis aufgezeichnet wurden (Status des Kältekreises,
  3-Wege-Ventil VW1, lokale Heizkreispumpe, Cloud-Zähler). An einer echten
  Anlage sind sie noch nicht live gelaufen.
- Kessel, iCom-Gateways, Raumregler, mehrere Wärmepumpen und das Kühlen
  folgen denselben Regeln, sind aber ungetestet.
- Die Art der Wärmequelle folgt Messwerten, die an einer echten
  Luft-Wasser-Wärmepumpe und in der Diagnose einer echten
  Sole-Wasser-Wärmepumpe zu sehen waren.
- Die aktuelle Leistungszahl und die Arbeitszahl eines Tages wurden mit
  automatisierten Tests und einer Wiedergabe eines Tages geprüft, der an einer
  echten Luft-Wasser-Wärmepumpe aufgezeichnet wurde (siehe unten). Die
  übrigen Zeiträume, das Nachfüllen aus den Anlagenaufzeichnungen und aus den
  Statistiken der Zähler, die Spreizungen und Sole-Wasser-Wärmepumpen sind
  nur mit automatisierten Tests geprüft; keiner davon ist bisher live an
  einer echten Anlage gelaufen.

## Aktivität eines Heizkreises und `hvac_action`

Jeder Heizkreis erhält den Enum-Sensor **Aktivität (berechnet)**
(`<gateway>:heatingCircuits:<hc>:calculated_activity`, standardmäßig
aktiviert). Die Klimaentitäten der Heizkreise verwenden für ihre
`hvac_action` dieselbe Regel; die Zonen eines Raumreglers behalten ihren
eigenen Zonenstatus und zeigen `defrosting` statt `heating`, solange die
Wärmepumpe der Anlage abtaut. Es werden nur die Standardaktionen verwendet:

| Aktivität | Wann |
|---|---|
| `off` | Die Betriebsart des Kreises ist aus, oder sein Heiz-/Kühlstatus (`currentSuWiMode`) ist aus (Sommer). Auch ein iCom-Kreis ohne die Betriebsart aus, der mit dem Sollwert 0 seiner Betriebsart ausgeschaltet ist, wie ihn sein Thermostat zeigt. Wie in der App außerdem, solange der Kreis heizt (nicht, solange er ruht) und sein manueller Sollwert (in Automatik sein vorübergehender Sollwert) auf dem vom Gateway dafür gemeldeten Eintrag „aus“ steht oder in Automatik der jetzt gültige Punkt seines aktiven Wochenprogramms „aus“ ist (nach der Uhr des Gateways), und solange er einem Urlaub folgt, dessen Heizbetrieb „aus“ ist (ein Urlaubsplatz eines iCom-Gateways oder ein Zeitraum der Urlaubsliste; auch beim Kühlen). |
| `defrosting` | Die Wärmepumpe taut ab (siehe unten); nur an einer Anlage, die überhaupt abtaut. |
| `idle` | Die Wärmequelle läuft nicht, läuft für Warmwasser oder den Pool, oder die Heizkreispumpe ist aus. |
| `heating` | Die Wärmequelle läuft für die Heizungsseite und die Heizkreispumpe läuft. |
| `cooling` | Wie Heizen, während ein Kühlsignal, der Verdichterstatus oder die Kühlsaison Kühlen meldet. Die Saison ist die, die das Thermostat zeigt, aus `currentSuWiMode` zusammen mit `heatCoolMode` (zum Beispiel ist `forced` mit `cool` Kühlen; siehe [Heiz- und Kühlsaison](heating-controls.md#heiz--und-kühlsaison)). |

Die Eingänge in ihrer Reihenfolge:

- Lauf: der Verdichter (seine Signale `SRC.CUHP.HMI.CompressorActive`,
  `SRC.CUHP.HP1.CompressorStatus`, der Status des Kältekreises, der
  Verdichterstatus) oder der Status der Wärmequelle (`flameStatus`, ein
  Brenner): läuft, wenn einer davon läuft; steht nur, wenn jeder mit einem
  Messwert steht;
- Seite: das 3-Wege-Ventil VW1 (`SRC.CUHP.HP1.DHWValve`, dann das Relais
  `SRC.RelayStatus.3WayValve`), der Status des Kältekreises, der
  Verdichterstatus, der Heizungsstatus eines Kessels (`chStatus`);
- Heizkreispumpe: `pumpStatus` des Kreises, das Pumpenrelais
  `SRC.CUHP.CH.HC<n>PumpRelay`, die Pumpenmodulation des Kreises.

Ohne aktuellen Messwert der Betriebsart des Kreises ist der Sensor nicht
verfügbar; mit der Betriebsart, aber ohne die Eingänge, die die Regel
braucht, ist er unbekannt, und die Klimaentität zeigt keine `hvac_action`.

Der Sensor entsteht nur für einen Heizkreis, für den die Anlage einen
Pumpenwert anbietet (`pumpStatus`, das Signal des Pumpenrelais oder
`pumpModulation`, Cloud oder lokal). Ohne einen solchen ist die Aktivität
unbekannt, sobald die Wärmequelle für die Heizung läuft, und die Entität
würde bei jedem Brennerstart nur zwischen unbekannt und `idle` wechseln. Ein
Sensor, der schon in der Registry steht, bleibt; die Klimaentität behält
ihre `hvac_action`-Regel (keine `hvac_action`, solange sie sich nicht
bestimmen lässt).

Signale kommen nicht im selben Moment an. Am Ende einer Warmwasserladung
kann das Ventil schon wieder auf der Heizungsseite stehen, während der
Kältekreis noch Warmwasser meldet oder bereits gestoppt hat;
widersprüchliche Messwerte zählen als keine Wärme für den Kreis (`idle`),
damit die Aktivität für die Minute dazwischen nicht `heating` zeigt.

<!-- site:defrosts -->

## Abtauungen

Nur eine Anlage mit Belegen dafür, dass sie abtaut, erhält diese
Entitäten: eine Wärmepumpe, deren gemeldeter Typ `air_water` (oder
`exhaustAir_water`) ist, eine mit einem Abtausignal oder Abtau-Flag, der
Lufteintrittstemperatur TL2 oder dem Ventilator der Außeneinheit, oder eine,
deren Status schon eine Abtauung gemeldet hat. Eine Sole-Wasser-Wärmepumpe
teilt sich die Reglerplattform und viele Signalnamen (4-Wege-Ventil,
Tropfwannenheizung, Kurbelwannenheizung) mit den Luftgeräten; sie erhält sie
nie, und ihre Kreise zeigen nie `defrosting`.

Abtauquellen in ihrer Reihenfolge: das Abtausignal des Hybrid-Managers
(`HYBMAN.CAN.DefrostActive`), der lokale Status des Kältekreises (`defrost`
oder `passive_defrost`), der Verdichterstatus der Cloud (`defrost`) und
`defrostActive` jeder Wärmequelle.

| Entität | Art | Standard |
|---|---|---|
| Abtauung aktiv (berechnet) | Binärsensor, Geräteklasse `running`; Attribute `detected_by` und `derived_from` | aktiviert |
| Abtauung (berechnet) | Ereignis `defrost_finished` | aktiviert |
| Letzte Abtauung (berechnet) | Zeitstempel-Sensor: der Beginn der letzten gezählten Abtauung, die übrigen Ereignisattribute als Attribute | aktiviert |
| Anzahl Abtauungen (berechnet) | Zähler, `total_increasing` | deaktiviert |
| Abtaudauer gesamt (berechnet) | Minuten, `total_increasing` | deaktiviert |
| Wärmeentnahme beim Abtauen (berechnet) | kWh, `total_increasing` | deaktiviert |
| Strom beim Abtauen (berechnet) | kWh, `total_increasing` | deaktiviert |

Das Ereignis `defrost_finished` enthält:

| Attribut | Inhalt |
|---|---|
| `started_at`, `ended_at`, `duration_min` | Vom ersten Messwert, der die Abtauung zeigt, bis zum ersten, der sie nicht mehr zeigt |
| `stages`, `stage_minutes` | Die Stellungen des 3-Wege-Ventils VW1 während der Abtauung in ihrer Reihenfolge (`heating`, `dhw`) und die Minuten jeder Stellung; leer ohne Messwert des Ventils |
| `heat_withdrawn_kwh` | Der Einbruch der Zähler der erzeugten Wärme (Heizung, Warmwasser, Pool; sonst gesamt) unter ihren Wert zu Beginn |
| `electricity_kwh` | Die Änderung der Verdichter- und Heizstab-Zähler zwischen Beginn und Ende |
| `electricity_kwh_from_power` | Die elektrische Leistung von Verdichter und Elektroheizstab, über die Abtauung integriert: linear zwischen den Messwerten (Trapez), der erste und letzte Messwert bis zum Beginn und Ende gehalten; `null` ohne Leistungsmesswerte oder wenn zwei Messwerte, oder ein Messwert und Beginn oder Ende, mehr als 2,5 Minuten auseinanderliegen |
| `outdoor_temp_start`, `air_inlet_temp_start` | Außentemperatur und TL2 zu Beginn, falls gelesen |
| `detected_by`, `derived_from` | Die Abtauquelle und jeder verwendete Eingang |

Grenzen:

- Abtauungen werden nur gezählt, solange Home Assistant läuft. Eine
  Abtauung, die bei einem Start schon läuft oder deren Quelle länger als
  15 Minuten nicht lesbar ist, wird nicht gezählt, weil ihr Beginn unbekannt
  ist.
- Die Dauer ist auf etwa ein Abfrageintervall genau (etwa eine Minute mit
  dem lokalen Zugang).
- Die Energie ist ungefähr: Die Zähler ändern sich nur alle paar Minuten und
  in Schritten von 0,01 kWh. Das Ereignis kommt deshalb bis zu 10 Minuten
  nach dem Ende, sobald jeder Wärmezähler wieder gestiegen ist oder diese
  Zeit um ist.
- Für den Strom gibt es zwei Werte. `electricity_kwh` kommt aus den Zählern
  und hat deren Auflösung: Eine Abtauung von sechs Minuten bewegt sie nur um
  wenige Hundertstel kWh, und die Änderung kann teilweise vor oder nach der
  Abtauung liegen. `electricity_kwh_from_power` folgt den
  Leistungsmesswerten, die der lokale Zugang etwa jede Minute liest; eine
  kurze Spitze oder ein kurzer Einbruch zwischen zwei Messwerten wird nicht
  erfasst. Ohne die lokalen Leistungsmesswerte ist er `null`. Die Zähler der
  Abtau-Summen verwenden den Wert aus den Zählern.
- Es gibt keine Einstufung als lange oder intensive Abtauung; stattdessen
  werden die rohe Dauer und Energie gemeldet.
- Ein einzelner Zählerwert, der weit danebenliegt (zum Beispiel eine als 0
  gelesene Sammlung), wird ignoriert: Ein Wärmewert, der mehr als 3 kWh unter
  seinem Wert zu Beginn liegt, gehört nicht zum Einbruch, und bei einer
  Stromänderung außerhalb von 0 bis 2 kWh ist `electricity_kwh` `null`. Eine
  Abtauquelle, die auf einen älteren Messwert zurückfällt (den der Cloud,
  vorher gelesen, während der lokale Zugang ausfällt), gilt als fehlend; sie
  beendet also weder eine Abtauung, noch startet sie eine.

<!-- site:cop-2 -->

## Warmwasserladungen

Eine Wärmepumpe, die ihre Warmwasserladungen zeigt, erhält
das Ereignis **Ladung (berechnet)** ihres Warmwasserkreises (Ereignistyp
`dhw_charge_finished`, standardmäßig aktiviert): ein Ereignis je
abgeschlossener Ladung, mit ihrer Wärme, ihrem Strom und ihrer
Leistungszahl. Es braucht einen Warmwasserkreis, einen Messwert der Seite,
in die die Wärmepumpe liefert (das 3-Wege-Ventil VW1 oder sein Relais, den
lokalen Status des Kältekreises oder den Verdichterstatus der Cloud), und
die Warmwasser-Zähler einer Wärmepumpe: `/heatSources/emon/dhwConsumption`
des Gateways ohne Brenneranteil, bei einer Hybridanlage die eigene Sammlung
der Wärmepumpe unter ihrer Wärmequelle
(`/heatSources/hs2/emon/dhwConsumption`). Es verwendet nur Messwerte, die
ohnehin abgefragt werden, und stellt keine eigene Anfrage.

Eine Ladung läuft, solange die Wärmequelle läuft und in den
Warmwasserbereich liefert, dieselbe Regel wie bei der
[Aktivität](#aktivität-eines-heizkreises-und-hvac_action). Eine Abtauung
während einer Ladung beendet sie nicht, startet keine neue und wird im
Ereignis gezählt; die Warmwasser-Stufe einer Abtauung außerhalb einer
Ladung ist keine Ladung, ebenso wenig der Moment, in dem das 3-Wege-Ventil
danach noch auf Warmwasser steht (eine Ladung, die mit dem ersten Messwert
nach einer Abtauung beginnt und innerhalb von 2 Minuten vorbei ist; eine
Ladung, die weiterläuft, zählt ab dem Ende der Abtauung).

| Attribut | Inhalt |
|---|---|
| `started_at`, `ended_at`, `duration_min` | Vom ersten Messwert, der die Ladung zeigt, bis zum ersten, der sie nicht mehr zeigt |
| `heat_kwh` | Die Änderung der erzeugten Wärme der Warmwasser-Zähler zwischen Beginn und Ende; der Einbruch während einer Abtauung ist verrechnet |
| `electricity_kwh` | Die Änderung des Stroms (Verdichter plus Heizstab; bei einer Hybridanlage der Verdichter) zwischen Beginn und Ende |
| `cop` | `heat_kwh` / `electricity_kwh`, wie bei den Arbeitszahlen: `null` unter 0,1 kWh Strom oder über 15 |
| `defrosts` | Abtauungen während der Ladung |
| `temperature_start_c`, `temperature_end_c` | Die Warmwassertemperatur (`/dhwCircuits/dhw1/actualTemp`) zu Beginn und am Ende, falls gelesen |
| `reason` | Nur wenn `heat_kwh`, `electricity_kwh` oder `cop` `null` ist: `counters_missing` (keine aktuellen Zähler zu Beginn oder am Ende), `burner_share` (ein Brenneranteil ohne Zähler der Wärmepumpe), `counters_implausible` (eine Änderung unter 0 oder über 40 kWh Wärme oder 20 kWh Strom, zum Beispiel eine als 0 gelesene Sammlung), `too_little_electricity` oder `implausible` |
| `derived_from` | Jeder verwendete Eingang |

Grenzen:

- Ladungen werden nur gezählt, solange Home Assistant läuft. Eine Ladung,
  die bei einem Start schon läuft, oder eine, deren Messwerte länger als
  15 Minuten fehlen (ein Ausfall), wird nicht gezählt, weil ihr Beginn oder
  Ende unbekannt ist; eine kürzere Lücke erhält die Ladung. Eine Abtauung
  ändert daran nichts: Eine solche Ladung zählt nicht ab dem Ende der
  Abtauung, ebenso wenig eine Ladung direkt nach einer Abtauung, während der
  Home Assistant gestartet ist.
- Die Dauer ist auf etwa ein Abfrageintervall genau. Die Zähler ändern sich
  nur alle paar Minuten und in Schritten von 0,01 kWh, daher hat eine kurze
  Ladung eine grobe Leistungszahl. Weil die Warmwasser-Zähler nur das
  Warmwasser zählen, wartet das Ereignis auf einen Zählerwert, der
  mindestens 10 Minuten nach dem Ende gelesen wurde (höchstens 30 Minuten,
  dann nimmt es den letzten Messwert); eine neue Ladung in dieser Zeit sendet
  es sofort.
- Mit synthetischen Messwerten und echten Abfragezyklen eines
  Cloud-Bestands getestet; erwartet, an keiner echten Anlage über viele
  Ladungen getestet.

## Netto-Wärmezähler

Die Zähler der erzeugten Wärme einer Wärmepumpe sinken, während sie abtaut:
um die Wärme, die sie aus dem Wasser zurückholt. Sie haben deshalb die
State-Class `total`. Zu jedem Zähler der erzeugten Wärme (gesamt, Heizung,
Warmwasser, Pool) gibt es einen Zähler **Netto-Wärme … (berechnet)** mit
der State-Class `total_increasing`: Er hält während eines solchen Einbruchs
und zählt erst oberhalb des bisher höchsten Messwerts weiter. Sein Attribut
`highest_reading` zeigt diesen Messwert. Ein Rückgang um mehr als 10 kWh
gilt erst dann als ersetzter oder zurückgesetzter Zähler, wenn er
15 Minuten über mindestens drei Messwerte angehalten hat; kürzere niedrige
Messwerte (zum Beispiel eine zweimal hintereinander als 0 gelesene
Sammlung) zählen nichts. Der Netto-Zähler behält dann seine Summe und zählt
mit den neuen Messwerten weiter. Springt der Zähler später auf mindestens
90 % des Messwerts vor diesem Rückgang zurück, war der Rückgang doch ein
Ausreißer, und auch der Weg zurück zählt nichts. Er beginnt beim Wert des
Geräts, wird gespeichert und sinkt nach einem Neustart nie. Standardmäßig
deaktiviert.

## Laufzeit je Start und Vorlauf über Sollwert

- **Mittlere Laufzeit je Start Heizen (berechnet)**: die Betriebsstunden
  Heizen einer Wärmequelle geteilt durch ihre Starts Heizen, in Minuten.
  Diagnose, aktiviert.
- **Vorlauf über Sollwert (berechnet)**: für die Wärmequelle der Vorlauf der
  Wärmepumpe nach dem Zuheizer (TC1; wo die Anlage ihn nicht meldet, die
  gemeldete Vorlauftemperatur, die hinter einem Puffer liegen kann) minus
  den aktuellen Vorlauf-Sollwert, solange die Wärmequelle für die Heizung
  läuft (nicht bei Warmwasser oder einer Abtauung); für einen Heizkreis mit
  eigenem Vorlauffühler seine Vorlauftemperatur (unter beiden Namen,
  `actualSupplyTemperature` oder `actualSupplyTemp`) minus das Signal seines
  Vorlauf-Sollwerts, solange der Kreis heizt. In Kelvin, Diagnose,
  aktiviert. Solange die Eingänge aktuell sind, die Wärmequelle den Kreis
  aber nicht beheizt (Stillstand, Warmwasser, Abtauung), ist der Wert
  unbekannt, wie die Leistungszahl und die Spreizung; nicht verfügbar ist er
  nur, wenn die Vorlauftemperatur oder ihr Sollwert fehlt.
  An einer echten Anlage mit einer Wärmepumpe an ihrer Mindestleistung lag
  der Vorlauf im normalen Betrieb einige Kelvin über dem Sollwert; siehe
  [Warum liegt der Vorlauf über dem Sollwert?](heating-controls.md#warum-liegt-der-vorlauf-über-dem-sollwert).

Ein Merkmal „Verdichter an der Mindestleistung“ gibt es nicht: Die Schwelle
würde auf keiner Angabe des Herstellers beruhen, und die Drehzahl des
Verdichters ist als eigener Messwert verfügbar.

## Art der Wärmequelle

Der Sensor **Wärmeerzeuger** hat das Attribut `heat_source_type`: `air`,
`brine` oder `water`, getrennt von `construction`. Zuerst entscheidet der
gemeldete Typ der Wärmepumpe. Ohne ihn zählen nur Messwerte, die es nur bei
einer Art gibt: ein Abtausignal, ein Abtau-Flag oder eine gemeldete
Abtauung, TL2 oder der Ventilator der Außeneinheit für Luft; ein Messwert
des Solekreises (Kollektortemperaturen, Solepumpe, Druck, Durchfluss) für
Sole. Jeder davon zählt nur mit einem aktuellen Wert:
Auch ein Abtau-Flag, das das Gateway ohne Wert aufführt, ist kein Beleg. Namen
gemeinsam genutzter Signale zählen nie, und widersprüchliche Belege ergeben
keinen Typ. Das Gateway meldet den Typ als `air_water` oder
`exhaustAir_water` (beide `air`) oder `liquid_water`, das Sole- und
Wasserkreise umfasst und als `brine` erscheint; `water` kommt daher heute
nicht aus dem gemeldeten Typ des Gateways. Mit solchen Belegen, aber ohne
Modul mit Produktnamen, entsteht der Sensor trotzdem, ohne Zustand und mit
`known: false`.

Die Diagnose zeigt den Typ und seine Belege (`heat_source_type`,
`heat_source_type_evidence`) und unter `unnamed_modules` die Modulzeilen
ohne Produktnamen, gezählt nach Hardwaretyp, nie mit Seriennummern.

## Luftqualitätsstufe und Solarzustand

**Luftqualität (Stufe, berechnet)** (standardmäßig deaktiviert) bewertet das
Kohlendioxid einer Lüftungszone (`/ventilation/{zone}/maxIndoorAirQuality`,
ppm) bis 1100 ppm als *Gut*, bis 1700 ppm als *Mittel* und darüber als
*Schlecht*. Der Platzhalter einer fehlenden Messung (65535) und ein Wert
unter 0 ergeben keine Stufe. Der Sensor ist verfügbar, solange der Messwert
aktuell ist.

**Solarzustand (berechnet)** (standardmäßig deaktiviert) jedes Solarkreises,
der seine Pumpenmodulation meldet (`/solarCircuits/{sc}/pumpModulation`),
sagt, was der Kreis für den Warmwasserspeicher tut:

1. der Kreis meldet, dass der Speicher seine Maximaltemperatur erreicht hat
   (`maxTemperatureReached` `yes`): *Speicher-Maximaltemperatur erreicht*;
2. mit der Speichertemperatur unten (`dhwTankBottomTemperature`) und dem
   Sollwert des ersten Warmwasserkreises
   (`/dhwCircuits/dhw1/currentSetpoint`, 0, solange seine Betriebsart `off`
   ist) über 0: Das Warmwasser ist bereit, wenn die Temperatur unten den
   Sollwert erreicht. Pumpe läuft und bereit: *Warmwasser bereit, Speicher
   heizt nach*; Pumpe läuft: *Heizt auf*; bereit: *Warmwasser bereit*; sonst
   kein Zustand;
3. ohne diese Werte: Läuft die Pumpe, *Heizt auf*, sonst kein Zustand.

Der Sensor ist verfügbar, solange die Pumpenmodulation oder das Kennzeichen
der Maximaltemperatur aktuell ist. Beide Sensoren sind nur mit
automatisierten Tests geprüft.

## Aktuelle Leistungszahl, Arbeitszahlen und Spreizungen

| Entität | Inhalt | Standard |
|---|---|---|
| Aktuelle Leistungszahl (berechnet) | Wärmeleistung geteilt durch die elektrische Leistung, solange der Verdichter läuft | aktiviert |
| Gesamt – Arbeitszahl heute (berechnet) | Wärme geteilt durch Strom seit Mitternacht | aktiviert |
| Gesamt – Arbeitszahl aktuelles Jahr (berechnet) | Dasselbe seit dem 1. Januar: die Jahresarbeitszahl des Kalenderjahres | aktiviert |
| Gesamt – Arbeitszahl seit Inbetriebnahme (berechnet) | Die Zähler des Geräts, wie sie sind | aktiviert |
| Gesamt – Arbeitszahl gestern / aktueller Monat / Vormonat / Vorjahr (berechnet) | Wie oben für diesen Zeitraum | aktiviert bei einer neuen Installation; eine vorhandene Entität behält ihren Zustand |
| Heizung – … und Warmwasser – … (berechnet) | Jeder Zeitraum je Betriebsart | deaktiviert |
| Spreizung Primärkreis (berechnet) | Verflüssigeraustritt TC3 (TC1 an einer Anlage ohne TC3) minus Rücklauf TC0 der Wärmepumpe, in Kelvin | aktiviert |
| Spreizung Sole (berechnet) | Soleeintritt minus Soleaustritt, in Kelvin; nur an Wärmepumpen mit beiden Soletemperaturen | deaktiviert |

Die Verhältniszahlen haben keine Einheit und die State-Class
`measurement`. Eine deaktivierte Arbeitszahl wird im Hintergrund trotzdem
berechnet und zeigt ihren Wert, sobald sie aktiviert wird. Die Entitäten
gibt es nur, wo ihre Messwerte vorhanden sind: Die aktuelle Leistungszahl
braucht die Wärmeleistung und die Verdichterleistung, die Arbeitszahlen
einen Zähler mit Wärme und Strom. Ein Kessel ohne Wärmepumpe bekommt keine
Arbeitszahlen: Seine Zähler enthalten den Brennstoff des Brenners und den
Hilfsstrom des Kessels, eine Arbeitszahl hätte dort nie einen Wert (seine
Kennzahl ist der Kesselwirkungsgrad). Erkannt wird eine solche Anlage an
ihrem Anlagentyp; solange er noch nicht bekannt ist, warten die
Arbeitszahlen eines Zählers mit Brennerenergie. Einträge solcher
Arbeitszahlen aus früheren Versionen werden entfernt, sobald die Anlage nach
ihren aktuellen Messwerten ein Kessel ist und es schon beim vorigen Start der
Integration war (ein einzelnes falsches Ergebnis bei einem Hybridsystem
entfernt also nichts), außer sie wurden in
Home Assistant geändert (Name, Entitäts-ID, Symbol, Bereich, Labels,
ausgeschaltet oder ausgeblendet); ein nur aktivierter Eintrag wird ebenfalls
entfernt, er hatte dort nie einen Wert. Eine später erkannte Wärmepumpe
bekommt ihre Arbeitszahlen wieder, und Home Assistant stellt einen entfernten
Eintrag mit seiner Entitäts-ID und seinen Einstellungen wieder her.

### Aktuelle Leistungszahl

Die Wärmeleistung ist die thermische Leistung des Kältekreises
(`SRC.CUHP.HP1.CompressorPower`, ein Messwert des lokalen Zugangs; an einer
echten Anlage stimmt er mit dem Wärmemengenzähler überein). Die elektrische
Leistung ist die des Verdichters (`compressor/powerElecActual`, sonst
`hs1/refrigerant/compressorElecPowerActual`) plus die des Elektroheizstabs
(`eHeater/powerElecActual`, sonst sein grober Messwert). Der Heizstab
wandelt seinen Strom eins zu eins in Wärme um, deshalb wird seine Leistung
auch zur Wärmeleistung addiert. Die Regelung berechnet die Leistung des
Heizstabs aus Stufe und Nennleistung; gemessen wird sie nicht (siehe
[Zuheizer-Leistung und -Verbrauch sind berechnet](entities.de.md#zuheizerwerte-sind-berechnet)).
Bei ausgeschalteten Heizstab-Sicherungen zählt sie trotzdem auf beiden
Seiten mit.

Die Leistungszahl wird nur angezeigt, solange der Verdichter läuft
(dieselbe Laufregel wie bei der Aktivität oben). Sie ist unbekannt, mit dem
Attribut `reason`:

- `defrosting`, solange die Wärmepumpe abtaut;
- `compressor_off`, solange der Verdichter steht;
- `starting` in den ersten fünf Minuten nach dem Start des Verdichters. Die
  Wärmeleistung steigt dann langsamer als die elektrische Leistung, eine
  Leistungszahl würde also viel zu hoch ausschlagen (bis zu 13,8 wurden
  beobachtet) oder null zeigen; sie würde auch die Langzeitstatistik
  verfälschen. Ein Verdichter, der beim Start von Home Assistant schon
  läuft, gilt als laufend: Sein Start ist unbekannt, daher wird seine
  Leistungszahl sofort angezeigt;
- `no_heat_output`, solange der Verdichter Strom aufnimmt, aber keine Wärme
  fließt (das Ende eines Laufs): Eine Leistungszahl von 0 gibt es nie;
- `inputs_missing` ohne aktuellen Messwert der Wärmeleistung, des
  Verdichters oder des Heizstabs (eine Anlage ganz ohne Messwert des
  Heizstabs addiert für den Heizstab nichts) oder unter 0,1 kW elektrischer
  Leistung (Start und Stopp);
- `cooling`, solange die Wärmepumpe kühlt (ihre eigenen Kühlsignale oder die
  Kühlsaison, während sie die Heizkreise versorgt; Warmwasser in der
  Kühlsaison bleibt eine Heiz-Leistungszahl). Ein Kühllauf ergibt keine
  Heiz-Leistungszahl: Seine Wärmeleistung ist null oder die Kälteleistung,
  der Quotient wäre also ein EER und würde sich in die Statistik der
  Heiz-Leistungszahl mischen;
- `implausible` über 10, wenn zu verschiedenen Zeitpunkten gelesene
  Messwerte nicht zusammenpassen (eine Wärmepumpe erreicht das nicht);
- `implausible_low`, wenn die Leistungszahl bei laufendem Verdichter zehn
  Minuten ohne Unterbrechung unter 1 bleibt. Keine Wärmepumpe liefert so
  lange weniger Wärme, als sie an Strom aufnimmt; der Messwert der
  Wärmeleistung ist dann eher eine elektrische Leistung, deren Bedeutung
  sich je Modell und Firmware unterscheidet. Ein kürzerer Einbruch unter 1
  wird unverändert angezeigt. Die zehn Minuten beginnen nach jedem Wert ab
  1 und nach jedem unbekannten Wert von vorn.

Eine unbekannte Leistungszahl kommt nicht in die Langzeitstatistik. Die
Grenzen (1 für zehn Minuten, 10) sind für eine Wärmepumpe vorsichtig
gewählt; die Verhältniszahlen der Zeiträume unten behalten ihre eigene
Grenze von 15.

Die Attribute zeigen die Wärmeleistung, die elektrische Leistung von
Verdichter, Heizstab und gesamt in kW, `side` (`circuit` oder `dhw`) und
`derived_from`. An einer Sole-Wasser-Wärmepumpe sagt
`brine_pump_included: false`, dass der Strom der Solepumpe nicht enthalten
ist. Ohne den lokalen Zugang gibt es keinen Messwert der Wärmeleistung und
damit keine aktuelle Leistungszahl.

### Arbeitszahlen

Jede Arbeitszahl ist unbekannt, solange der Zeitraum weniger als 0,1 kWh
Strom enthält, zum Beispiel in den ersten Minuten nach Mitternacht. Ihr
Attribut `reason` ist dann `too_little_electricity`.

Nach einem Start von Home Assistant bleiben die Arbeitszahlen von gestern,
der Monate und der Jahre unbekannt (`reason: history_loading`), bis die
Anlagenaufzeichnungen und die Statistiken der Zähler einmal gelesen sind,
etwa zwei Minuten nach dem Start. Vorher würde ein solcher Zeitraum nur
heute enthalten und den Wert von heute zeigen. Heute und seit
Inbetriebnahme warten nicht darauf.

Eine Arbeitszahl ist die erzeugte Wärme eines Zeitraums geteilt durch den
Strom (Verdichter plus Heizstab) desselben Zeitraums, für Heizung,
Warmwasser und gesamt. Die Änderung der Zähler enthält den Einbruch beim
Abtauen der Wärmepumpe, die aus dem Wasser zurückgeholte Wärme ist also
verrechnet.

| Zeitraum | Wärme und Strom aus |
|---|---|
| Heute | Den Zählern jetzt minus den Zählern um Mitternacht |
| Frühere Tage | Wärme und Strom eines Tages aus derselben Quelle: den Langzeitstatistiken der Zähler, wo sie beides haben, sonst den Anlagenaufzeichnungen, wo diese beides haben |
| Seit Inbetriebnahme | Den Zählern des Geräts |

- Die Zähler um Mitternacht sind die letzten Messwerte vor Mitternacht,
  solange Home Assistant läuft (höchstens 30 Minuten vor dem ersten Messwert
  des Tages), auch wenn sich die Zähler nicht geändert haben. Das gilt für
  jede Betriebsart für sich: Eine Sammlung, die zuletzt früher gelesen wurde
  (zum Beispiel nach einem Serverfehler pausiert), beginnt den Tag nicht mit
  ihrem alten Messwert, der die Energie des Abends in den neuen Tag
  verschieben würde. Messwerte, die mehr als 10 % unter dem vorherigen
  liegen, werden ignoriert, bis der Rückgang 15 Minuten über mindestens drei
  Messwerte angehalten hat.
  Nach einem Start während des Tages und für eine Betriebsart, die in den
  letzten 30 Minuten vor Mitternacht nicht gelesen wurde, sind sie die
  Langzeitstatistik der Zähler in der Stunde vor Mitternacht. Ohne beides
  bleibt heute bis zur nächsten Mitternacht unbekannt. Der Beginn des Tages
  wird gespeichert, ein Neustart behält ihn also.
- Wärme und Strom eines Tages kommen für jede Betriebsart immer aus
  derselben Quelle: zuerst aus den Zählern, denn sie sind vollständig und
  verrechnen das Abtauen. Die Anlage lässt eine Stunde mit negativer Energie
  (eine Abtauung, die Wärme aus dem Warmwasser zurückholt) in ihrer
  Stundenaufzeichnung aus; ihr Warmwasser ist an einem solchen Tag deshalb zu
  hoch, und Heizung plus Warmwasser liegt über Gesamt (siehe
  [Anlagenaufzeichnungen](recordings.de.md#zeitraum-entitäten)). Wärme aus
  der einen und Strom aus der anderen Quelle ließen einen Tag, den die Anlage
  nur teilweise aufgezeichnet hatte, besser aussehen, als er war (an einer
  echten Anlage 4,62 statt 4,37 für Heizung an einem Tag mit sechs nicht
  aufgezeichneten Stunden). Die Attribute `heat_source` und
  `electricity_source` nennen die Quelle; nur wo keine der beiden Quellen
  beide Größen eines Tages hat, kommt jede von dort, wo sie vorhanden ist.
  Die App des Herstellers zeigt die aufgezeichnete Wärme je Betriebsart,
  ihre Werte (und Arbeitszahlen) für Heizung und Warmwasser können also
  höher sein als diese. Ein Tag, den die Statistiken der Zähler nur teilweise
  abdecken (der erste Tag eines neuen Zählers), zählt nie. Ist Home
  Assistant einen ganzen Tag aus, landet die Energie dieses Tages in der
  Änderung der Zähler am nächsten Tag; wo die Aufzeichnungen den Tag selbst
  füllen, zählen auch die Zähler der Nachbartage nicht, damit nichts doppelt
  gezählt wird.
- Mit [Anlagenaufzeichnungen](recordings.de.md) reicht der Verlauf bis zum
  ersten aufgezeichneten Tag zurück, auch bei einer neuen Installation: Sie
  springen für die Tage ohne Statistiken der Zähler ein. Es zählen nur Tage,
  die die Aufzeichnungen bestätigt haben, und nur Tage, die die Anlage
  vollständig aufgezeichnet hat: Ein Tag mit weniger Stunden, als er hat (die
  Anlage war eine Zeit lang aus oder nicht erreichbar), ist kein Tag der
  Aufzeichnungen (`days_recorded_incomplete` in der Diagnose). Ein Tag, an
  dem ein Teil des aufgezeichneten Stroms (Verdichter oder Elektroheizstab)
  keine Daten hat, ist ebenfalls kein Tag der Aufzeichnungen; ein solcher Tag
  zählt also nie den Verdichter allein. Ebenso wenig ändert sich der Wert
  eines Tages, wenn die Aufzeichnung von gestern nach Mitternacht bestätigt
  wird. Ein Monat, dessen Tage nicht alle bekannt sind, nimmt den Monatswert
  der Anlage (an manchen Anlagen ganze kWh). Das gilt auch für
  einen abgeschlossenen Monat mit einem Tag, dessen Wärme aus den
  Aufzeichnungen kommt (keine Statistik der Zähler für diesen Tag, zum
  Beispiel bei einer neuen Installation, und bei der Wärmepumpe einer
  Hybridanlage, deren eigene Aufzeichnungen zuerst zählen): Die Anlage lässt
  eine Abtauung in ihren Tagen aus, deren Warmwasser ist also zu hoch,
  während ihr Monatswert sie verrechnet. Bis die Anlage diesen Wert bestätigt
  hat (lokal meist in den ersten Stunden des Folgemonats, aus der Cloud nach
  ein bis zwei Tagen) oder ohne Monatswert summiert der Monat seine Tage, und
  das Attribut `defrost_not_netted_days` nennt, wie viele davon aus den
  Aufzeichnungen kamen. Ein Monat, dessen Tage alle aus den Zählern kommen,
  behält deren Summe, ebenso ein Monat mit einem nur teilweise
  aufgezeichneten Tag, den die Zähler haben (dem Monatswert fehlen diese
  Stunden). Ohne Aufzeichnungen werden die Langzeitstatistiken der Zähler
  verwendet, wo Home Assistant sie hat.
- Unter 0,1 kWh Strom oder über 15 ist eine Arbeitszahl unbekannt.
- **Brenneranteil:** Eine Arbeitszahl teilt Wärme durch den Strom der
  Wärmepumpe. Meldet die Anlage Brennerenergie über null in der
  Zähler-Sammlung oder wird eine Hybridanlage erkannt, ist nicht bekannt,
  welcher Anteil der erzeugten Wärme vom Kessel stammt; die Arbeitszahl ist
  dann unbekannt mit dem Attribut `reason: burner_share`, statt eines Werts,
  der zu hoch sein kann. Die Zähler bleiben in den Attributen. Eine
  Hybridanlage erkennt die Integration an den Signalen eines
  Hybrid-Managers, an den Ressourcen der Hybridsteuerung, an einem System-
  oder Wärmequellentyp, der eine Hybridanlage nennt, und
  an der [Anlagenart](system-components.md#anlagenart): an einem
  Hybrid-Manager am Hybridplatz der Komponentenliste (Typ 248 ab Version
  06.01 oder Typ 16, auf einem K30-Gateway ab Firmware 08.02.02 oder einem
  K40-Gateway ab Firmware 11.00.00) oder an einer Wärmequelle, die eine
  Wärmepumpe meldet, neben einer, die einen Kessel meldet. Diese beiden
  Belege kommen nur hinzu; ein Komponentenname zählt nie, und bis die
  gespeicherte Zeile des Anlagenmodells nach einem Start gelesen ist, gelten
  die bisherigen Belege. Der Systemtyp `eHybrid` ist eine Wärmepumpe mit
  Zusatzheizer und kein Beleg für eine Hybridanlage; es entscheidet der Typ
  ihrer ersten Wärmequelle. Eine Anlage, deren erste Wärmequelle einen
  Kesseltyp meldet, während ihre Hybridsteuerung die Außeneinheit als nicht
  verbunden meldet (`NOT_CONNECTED`), ist nie eine Hybridanlage, was sonst
  auch vorhanden ist. Eine solche Hybridanlage ohne Brennerzähler erhält die
  Arbeitszahlen ihrer Wärmepumpe, wenn die Wärmepumpe eigene Zähler meldet
  (siehe unten), sonst aus den eigenen Aufzeichnungen der Wärmepumpe; die
  Aufzeichnungen von `hs2` werden für eine Hybridanlage auch ohne Zähler
  gelesen (siehe
  [Anlagenaufzeichnungen](recordings.de.md#die-wärmepumpe-einer-hybridanlage)).
  Hybridanlage über eine Hybrid-Manager-Komponente: mit synthetischen
  Komponentenlisten getestet; an einer echten Hybridanlage mit
  Hybrid-Manager noch nicht bestätigt (#138). Die Regel betrachtet den
  Brennerzähler der Sammlung (seit Inbetriebnahme), nicht einen einzelnen
  Zeitraum: Hat eine Anlage einmal Brennerenergie gemeldet, bleiben ihre
  Arbeitszahlen unbekannt. Eine Wärmepumpe ohne Brenneranteil ist nicht
  betroffen.
- **Hybridanlagen mit Zählern der Wärmepumpe:** Die Zähler des Gateways
  (`/heatSources/emon/...`) zählen die Wärme des Kessels. Meldet die
  Wärmepumpe eigene Zähler unter ihrer Wärmequelle (zum Beispiel
  `/heatSources/hs2/emon/totalConsumption` mit `outputProduced` und ihrem
  Strom, ebenso für Heizung und Warmwasser), werden die Arbeitszahlen aller
  Zeiträume (heute, gestern, Monat, Jahr, seit Inbetriebnahme) und die
  Umweltenergie allein aus diesen Zählern berechnet: Wärme der Wärmepumpe
  durch Strom der Wärmepumpe. Die Wärme des Kessels fließt nie ein. Das
  Attribut `basis: heat_pump_counters` zeigt das an, `derived_from` nennt
  die Sammlung der Wärmepumpe. Strom der Wärmepumpe ist ihr Teil
  `electricity`, sonst `compressor` plus `eheater`; meldet ihre Sammlung gar
  keinen Teil `eheater` (die Wärmepumpe einer Hybridanlage hat keinen
  Elektroheizstab, #138), zählt `compressor` allein. Die Sammlungen des
  Gateways brauchen weiterhin beide Teile, außer bei einer solchen
  Hybridanlage: Eine Sammlung des Gateways ohne eigene Teile `compressor`
  und `eheater` (sie zählt Wärme, Brenner und Hilfsstrom des Kessels) nimmt
  die Umweltenergie aus den Zählern der Wärmepumpe derselben Betriebsart,
  auch ohne Brenneranteil, und die Entität *Gesamt – Umweltenergie
  (berechnet)* entsteht daraus (#138). Das Gateway führt außerdem
  Aufzeichnungen der Wärmepumpe unter ihrer Wärmequelle
  (`/recordings/heatSources/hs2/emon/<total|ch|dhw>/<outputProduced|compressor>`,
  siehe [Anlagenaufzeichnungen](recordings.de.md)). Die Arbeitszahlen von
  gestern, der Monate und der Jahre nehmen Wärme und Strom (den Verdichter)
  zuerst aus diesen Aufzeichnungen, sodass ein Monat oder ein Jahr bis zum
  ersten aufgezeichneten Tag vollständig ist; die Langzeitstatistiken der
  Zähler-Entitäten der Wärmepumpe zählen nur, wo diese Aufzeichnungen
  fehlen. Die eigenen Aufzeichnungen des Gateways zählen den Kessel und
  fließen nie in diese Arbeitszahlen ein. Ohne die Aufzeichnungen der
  Wärmepumpe bleibt ein Monat oder ein Jahr allein aus den Zählern unbekannt
  (`reason: partial_period`), solange seine Tage mit Wert weniger als die
  Hälfte der bisherigen Tage des Zeitraums (heute eingeschlossen) abdecken;
  das Attribut `coverage_percent` zeigt diesen Anteil immer. Das Attribut
  `environmental_energy_kwh` nennt die Umweltenergie des Zeitraums (Wärme
  minus Strom; entfällt, wenn negativ, und solange der Wert einen Zeitraum
  nur teilweise abdeckt). Ohne solche Zähler (keine eigene Wärmemenge, kein
  Strom oder kein aktueller Wert) bleibt der Wert unbekannt mit
  `reason: burner_share`, außer die eigenen Aufzeichnungen der Wärmepumpe
  antworten: Bei einer Hybridanlage, deren Wärmepumpe keine eigenen Zähler
  meldet, kommen die Arbeitszahlen von gestern, der Monate und der Jahre
  allein aus ihren Aufzeichnungen von Wärme und Verdichter unter `hs2`
  (`basis: heat_pump_recordings`; `derived_from` nennt diese Aufzeichnungen,
  `environmental_energy_kwh` die Wärme minus Strom, entfällt, wenn negativ).
  Heute nimmt die bisher aufgezeichneten Stunden, soweit sie gelesen wurden
  (ohne zusätzliche Cloud-Abrufe dafür); seit Inbetriebnahme bleibt
  unbekannt mit `reason: heat_pump_recordings_only`. Beide Aufzeichnungen
  der Betriebsart müssen geantwortet haben; die Grenzen der Arbeitszahlen
  gelten wie sonst. Erwartet, an keiner echten Anlage getestet. Der
  Wirkungsgrad des Kessels gehört nicht zu diesen Arbeitszahlen;
  K30/K40-Kessel und Raumregler erhalten einen eigenen Wert (siehe unten).
  Über die Cloud liest die Integration nur die Gesamtzähler der Wärmepumpe
  (`/heatSources/hsN/emon/totalConsumption`), nicht ihre Zähler für Heizung
  und Warmwasser. Eine Hybridanlage, die nur über die Cloud angebunden ist,
  erhält daher die Gesamt-Arbeitszahlen und die Umweltenergie der
  Wärmepumpe, während die Arbeitszahlen für Heizung und Warmwasser unbekannt
  bleiben (`reason: burner_share`). Ein lokaler Zugang liest auch die Zähler
  für Heizung und Warmwasser, wo das Gateway sie anbietet.
- Eine Arbeitszahl bleibt sichtbar, wenn ihr Zeitraum sehr wenig Wärme
  enthält, ihr Attribut `note` ist dann aber `little_heat`, und
  `little_heat_below_kwh` nennt die Grenze: 5 kWh Wärme für heute und
  gestern, 30 kWh für einen Monat, ein Jahr und seit Inbetriebnahme. Eine
  solche Verhältniszahl beruht auf wenigen Daten und sagt wenig aus; sonst
  ändert sich nichts, es kommt keine Entität hinzu, und der Wert wird nicht
  ausgeblendet. Die Attribute werden nicht aufgezeichnet.

Attribute: `period_start`, `period_end` (der letzte Tag), `heat_kwh`,
`electricity_kwh`, `heat_source` und `electricity_source` (`counters`,
`local_recording`, `cloud_recording`, `local_and_cloud_recording`, mit `+`
verbunden, wenn die Tage aus mehreren kamen), `days` (Tage mit Wert),
`missing_days` (Tage des Zeitraums ohne Wert, heute eingeschlossen, solange
sein Beginn unbekannt ist), `defrost_not_netted_days` (nur wenn über 0: Tage
abgeschlossener Monate, die aus den Aufzeichnungen der Anlage summiert sind,
weil ihr Monatswert noch nicht bestätigt ist, fehlt oder für einen nur
teilweise aufgezeichneten Tag nicht verwendet wird, siehe oben),
`first_day` (der erste Tag des Verlaufs, wenn er im Zeitraum liegt) und
`derived_from` (die Zähler-Sammlung mit `local` oder `cloud`, die
aufgezeichneten Pfade mit `recording`). Für die Wärmepumpe einer
Hybridanlage außerdem `basis`, `coverage_percent` und
`environmental_energy_kwh` (siehe oben).

Eine Wiedergabe eines Tages, der an einer echten Luft-Wasser-Wärmepumpe
aufgezeichnet wurde (Wärmeleistung, Leistung von Verdichter und Heizstab
und die Zähler, wie Home Assistant sie aufgezeichnet hat), prüft die beiden
Methoden gegeneinander: Die integrierte Wärmeleistung und elektrische
Leistung stimmen mit den Zuwächsen der Zähler an diesem Tag auf 3 % überein
(etwa +1 % bei der Wärme und −0,5 % beim Strom), ebenso ihr Verhältnis.

In einer Wärmepumpenkaskade (Systemtyp `heatpump_cascade`), deren
primärer Zuheizer über ein 0–10-V-Signal angesteuert wird
(`/heatSources/additionalHeater/primary/type` `electric_10v_xcu` oder
`fossil_10v_xcu`), tragen die Arbeitszahlen und die
aufgezeichnete erzeugte Wärme und Heizstab-Energie die Attribute
`auxiliary_heater_not_included: true` und `auxiliary_heater_type`: Die
Werte enthalten diesen Zuheizer nicht. Die Werte selbst bleiben unverändert.
Eine einzelne Wärmepumpe, ein anderer Zuheizer-Typ, ein unbekannter
Systemtyp oder kein gemeldeter Typ ergibt kein Attribut. Erwartet, an keiner
echten Anlage getestet.

### Spreizungen

- **Spreizung Primärkreis:** Vorlauf minus Rücklauf TC0
  (`returnTemperature`, sonst das Signal `SRC.CUHP.HP1.ReturnTemp`), nur
  solange die Primärpumpe läuft (ihr Relais, sonst ihre Drehzahl oder ihr
  Durchfluss über null; sonst `reason: pump_off`). Der Vorlauf ist
  der Verflüssigeraustritt TC3 (`/heatSources/{hs}/supplyFlowCondenserTemp`),
  über den die Wärmepumpe ihre eigene Spreizung regelt: TC1 liegt hinter dem
  Zuheizer, trägt also dessen Wärme, und zeigt rund um Warmwasserladungen und
  Abtauungen andere Werte als TC3. TC3 wird wie jeder Eingang gelesen, zuerst
  der lokale Messwert, sonst der der Cloud; die Cloud liest TC3 jede Minute
  zusammen mit TC1 und dem Rücklauf (siehe
  [Anfrageverhalten](request-behavior.md)). Eine Anlage, die TC3 anbietet,
  verwendet ihn immer: Ohne aktuellen Messwert von TC3 ist die Spreizung
  unbekannt (`reason: inputs_missing`), nie TC1 an seiner Stelle. Nur eine
  Anlage ohne TC3, mit mehreren TC3-Messwerten oder eine
  Wärmepumpenkaskade (bei der unbekannt ist, welcher TC3 zum gemeinsamen
  Vor- und Rücklauf gehört) behält TC1 (`additionalHeater/flowTemp`, sonst
  das Signal `SRC.IntFlowTemp`). Das Attribut `supply_source` sagt, welchen
  Vorlauf die Anlage verwendet (`tc3` oder `tc1`), `supply_temperature`
  zeigt seinen Wert, und `derived_from` nennt den verwendeten Messwert. Hört
  der lokale Zugang auf, TC3 zu lesen, während er den Rücklauf noch liest,
  zählt die Kopie von TC3 aus der Cloud (alle 15 Minuten gelesen, solange der
  lokale Wert angezeigt wird), bis die Cloud ihn erneut gelesen hat, etwa einen
  Zyklus. Die Spreizung gibt es nur, wo TC1 angeboten wird; TC3 allein erzeugt
  keine. Während einer Abtauung ist die Spreizung negativ (Wärme fließt in
  die Wärmepumpe zurück), ebenso beim Kühlen. TC0 ist nur dann der Rücklauf des
  Heizkreises, wenn die Heizkreispumpe PC1 mindestens so viel Wasser fördert
  wie die Primärpumpe PC0; bei mehr Durchfluss in PC0 mischt sich der
  Vorlauf über den Puffer in den Rücklauf. Das Attribut
  `return_is_circuit_return` sagt, welcher Fall vorliegt (`null` ohne beide
  Durchflüsse); `primary_flow` und `circuit_flow` zeigen die Durchflüsse.
- **Spreizung Sole:** Soleeintritt (`brineCircuit/collectorInflowTemp`)
  minus Soleaustritt (`brineCircuit/collectorOutflowTemp`), solange die
  Solepumpe läuft, ohne Messwert der Solepumpe, solange der Verdichter
  läuft; positiv, solange die Wärmepumpe dem Erdreich Wärme entzieht,
  negativ beim Kühlen (passive oder aktive Kühlung gibt Wärme an das Erdreich
  ab). Standardmäßig deaktiviert.

### Kesselwirkungsgrad (K30/K40)

*Erwartet, an keinem echten Kessel getestet.* K30/K40-Gateways, deren
Energiesammlungen (`/heatSources/emon/{total,ch,dhw}Consumption`)
Brennerenergie über null und die erzeugte Wärme melden, erhalten einen
berechneten Kesselwirkungsgrad je Zeitraum, wie die Arbeitszahlen: heute,
gestern, dieser und letzter Monat, dieses und letztes Jahr und seit
Inbetriebnahme; jeweils für Heizung, Warmwasser und gesamt. Gesamt ist
standardmäßig aktiviert, Heizung und Warmwasser sind deaktiviert. Jeder Name
endet auf „(berechnet)“, zum Beispiel „Gesamt – Kesselwirkungsgrad
aktueller Monat (berechnet)“.

- Formel: (Wärme + Solarwärme) / (Brennstoff + Kessel-Hilfsstrom) × 100,
  höchstens 150 %: Ein höherer Rechenwert wird als 150 % angezeigt. Die
  Wärme ist `outputProduced` der Sammlung, der Brennstoff ihr Teil `burner`
  und der Hilfsstrom ihr Teil `electricity`. Solarwärme zählt nur gesamt und
  nur, wo die Anlage sie meldet (der Teil `solar` der Gesamtsammlung, die
  Aufzeichnung `/recordings/heatSources/emon/total/solar`); ohne sie wird
  nichts addiert. Wie in der App ist die Solarwärme enthalten, der Wert kann
  daher über 100 % liegen (bis zur Grenze von 150 %). Das Attribut
  `efficiency_without_solar_percent` zeigt den Wert ohne die Solarwärme,
  ebenso begrenzt.
- Mit weniger als 0,1 kWh Brennstoff im Zeitraum ist der Wert unbekannt
  (`reason: too_little_fuel`). Ohne den Strom des Kessels zählt er als 0,
  und `auxiliary_electricity_included` ist `false`.
- Seit Inbetriebnahme kommt aus den Zählern der Sammlung, heute aus den
  Zählern seit Mitternacht (wie bei den Arbeitszahlen), die übrigen
  Zeiträume aus den Aufzeichnungen der Anlage von Wärme, Brenner,
  Hilfsstrom und Solarwärme (stündlich gelesen, solange es den Wert gibt),
  sonst aus den Langzeitstatistiken der Zähler. Ein Tag zählt nur, wenn
  seine Wärme und sein Brennstoff bekannt sind; ein vergangener Monat ohne
  alle seine Tage nimmt die Monatswerte der Anlage. Bis der Verlauf nach
  einem Start gelesen ist, sind die Monate und Jahre unbekannt
  (`reason: history_loading`); ohne Daten ist der Grund `no_data`.
- Hybridanlagen erhalten keinen Kesselwirkungsgrad, weil ihre Sammlungen
  auch die Wärme der Wärmepumpe zählen: ein erkannter Hybrid-Manager oder
  Hybrid-Systemtyp, die Anlagenart `hybrid`, eine Wärmequelle mit eigenen
  Zählern der Wärmepumpe oder ein Verdichter-Teil in der Gesamtsammlung des
  Gateways. Ein bereits vorhandener Wert bleibt unbekannt mit
  `reason: hybrid_system`.
- Raumregler berechnen ihren Kesselwirkungsgrad ohne Solarwärme und ohne die
  Grenze von 150 % (siehe unten).

Attribute (nicht aufgezeichnet): `period_start`, `period_end` (der letzte
Tag), `days`, `missing_days`, `first_day`, `heat_kwh`, `fuel_kwh`,
`auxiliary_electricity_kwh`, `auxiliary_electricity_included`, `solar_kwh`
(nur wo gemeldet), `efficiency_without_solar_percent`, `derived_from` (die
Sammlung mit `local` oder `cloud`, die aufgezeichneten Pfade mit
`recording`) und `reason`.

## Raumregler: Werte aus der Energiehistorie

*Erwartet, ungetestet.* Raumregler (EasyControl, MyMode, CT200, TC100.2)
erhalten eigene berechnete Werte aus der importierten Energiehistorie (siehe
[Raumregler](room-controllers.md)). Sie verwenden die aufgezeichneten
Statistiken und senden keine zusätzliche Anfrage an die Cloud. Wie die
Historie beruhen sie auf Werten, die als kWh erwartet, aber nicht bestätigt
sind (Attribut `unit_basis: kwh_expected`). Jeder Wert existiert für diesen
Monat, den letzten Monat, dieses Jahr und das letzte Jahr; die Historie
kennt nur abgeschlossene Tage, daher gibt es keinen Wert für heute. Jeder
Name endet auf „(berechnet)“.

- **Leistungszahl** (gesamt standardmäßig aktiviert, Heizung, Warmwasser
  und Kühlen deaktiviert): Wärme der Wärmepumpe geteilt durch ihren Strom im
  Zeitraum; gesamt umfasst Heizung, Warmwasser und Kühlen. Wie in der App
  enthält der Gesamtwert das Kühlen; für den Wirkungsgrad des Heizens die
  Werte für Heizung und Warmwasser verwenden. Der Elektroheizstab zählt
  nicht zur Leistungszahl; seine Energie zeigt das Attribut
  `electric_heater_kwh`. Mit weniger als 0,1 kWh Strom ist der Wert
  unbekannt (`reason: too_little_electricity`), über 15 ebenfalls
  (`reason: implausible`); ein fehlender Stromwert wird nie als 1
  angenommen.
- **Kesselwirkungsgrad** (gesamt aktiviert, Heizung und Warmwasser
  deaktiviert): Kesselwärme geteilt durch Gas, in Prozent, wie in der eigenen
  Energieansicht des Reglers. Der eigene Strom des Kessels steht nicht im
  Nenner; er bleibt als Attribut `auxiliary_electricity_kwh` sichtbar, und
  `auxiliary_electricity_included` ist immer `false`. Solarwärme zählt
  nicht, und ein Wert über 150 % wird angezeigt, wie er ist. Mit weniger als
  0,1 kWh Gas ist der Wert unbekannt (`reason: too_little_fuel`). Der
  Korrekturfaktor für Kesselwerte gilt für Kesselwärme und Gas gleichermaßen
  und ändert diesen Wert daher nicht.
- **Wärmepumpenanteil an der Wärme** (deaktiviert, nur mit Kessel- und
  Wärmepumpenwerten): die Wärme der Wärmepumpe (Heizen, Warmwasser und
  Kühlen) als Anteil an Kesselwärme, Wärme der Wärmepumpe und dem Solarwert
  der Historie (`pS`, importiert als „Solarstrom erzeugt“) zusammen, mit den
  Teilen als Attribute. Wie in der App enthält die Wärme der Wärmepumpe auch
  hier das Kühlen.
- **Umweltenergie** ist keine Entität, sondern eine Statistik des
  Historien-Imports: Wärme der Wärmepumpe minus ihr Strom für Heizen,
  Warmwasser, Kühlen und gesamt. Anders als bei der Umweltenergie anderer
  Anlagen oben ist das Kühlen enthalten, und ein Tag, an dem der Strom die
  Wärme übersteigt, zählt negativ, die Summe kann also sinken. Beim Kühlen
  ist dieser Teil wie in der App die Kühlenergie minus der Strom; physikalisch
  ist das keine Umweltenergie (beim Kühlen gibt die Wärmepumpe Wärme an die
  Umgebung ab). Das Attribut `environmental_energy_kwh` der Leistungszahl
  verwendet denselben Wert.
- Bis der Recorder nach einem Start gelesen ist, sind die Werte unbekannt
  mit `reason: history_loading`. Sie werden nach jedem Import-Lauf und kurz
  nach Mitternacht erneut gelesen. `days` und `missing_days` zählen die Tage,
  die der Import abdeckt.

## Leistungsbegrenzung und Warmwasser-Zustand

- **Leistungsbegrenzung gesamt (berechnet)**
  (`<gateway>:system:power_limitation_total`, Binärsensor, standardmäßig
  deaktiviert): wie in der App an, solange die Leistungsbegrenzung
  (`/system/powerLimitation/active`) oder der Leistungswächter
  (`/system/powerGuard/active`) „on“ meldet oder eine Leistungsbeschränkung
  den Zuheizer der Heizung, des Warmwasserspeichers oder des Primärkreises
  oder den Kältekreis begrenzt (`powerElecLimitation`, `powerGuard` oder
  `powerPeakShaving` unter `/system/powerConstraints/affectedDomain/`). An
  einer Hybridanlage zählt nur die Leistungsbegrenzung. Aus, solange einer
  dieser Werte aktuell ist und keiner begrenzt; ohne jeden nicht verfügbar.
- **Warmwasser-Zustand (berechnet)**
  (`<gateway>:heatSources:hot_water_state_calculated`, diagnostischer
  Enum-Sensor, standardmäßig deaktiviert; an einer Wärmepumpenanlage, die
  ihren Verdichterstatus und Warmwasserkreise meldet): `heating_up`, solange
  der Verdichter oder der elektrische Zuheizer für Warmwasser läuft; `off`,
  solange jeder Warmwasserkreis sein Extra-Warmwasser als gestoppt und seine
  aktive Stufe als `off` meldet; `unknown` ohne diese Werte; sonst `on`.
  An einer Anlage mit MID-Regler (Komponente 158) tritt der aktuelle Sollwert
  an die Stelle der aktiven Stufe: unter 30 °C zählt als aus.

Beide werden aus Werten berechnet, die die Integration ohnehin zeigt, und sind
erwartet, an keiner echten Anlage getestet.
