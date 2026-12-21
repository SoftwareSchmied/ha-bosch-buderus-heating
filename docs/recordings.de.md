# Aufzeichnungen der Anlage

Die Wärmepumpe zeichnet ihre eigenen Werte je Stunde, je Tag und je Monat
auf: erzeugte Wärme, Strom von Verdichter und Elektroheizstab je
Betriebsart (gesamt, Heizung, Warmwasser, Kühlen, Pool), Starts, Laufzeit,
die Außentemperatur und die Vorlauftemperatur. Gas- und Hybridanlagen
zeichnen unter Umständen auch Brenner-, Solar- und Lüftungswerte auf. Die
Integration liest diese Aufzeichnungen und

- zeigt **Zeitraum-Entitäten** für gestern, den Vormonat, das Vorjahr, den
  aktuellen Monat und das aktuelle Jahr, und
- kann **die Stundenwerte in die Langzeitstatistik** von Home Assistant
  **übernehmen** (standardmäßig aus, siehe
  [Übernahme](#übernahme-in-die-statistik)).

An einer echten Anlage getestet: Die nur lesenden Antworten des lokalen
Datenports und der Cloud (beide Formen, Werte und Versätze) wurden
miteinander und mit den Zählern einer echten Wärmepumpe verglichen.
Erwartet, an keiner echten Anlage getestet: das stündliche Lesen über Tage,
der Wechsel zwischen lokal und Cloud, die Übernahme in die Statistik, die
Zeitumstellung (erste Umstellung am 28. März 2027) und jede Aufzeichnung von
Gas-, Hybrid-, Solar-, Pool- und Lüftungsanlagen.

## Woher die Werte kommen

1. **Lokaler Datenport** (bevorzugt): mit einem eingerichteten lokalen
   Zugang. Nach jedem Start von Home Assistant wird jede Aufzeichnung einmal
   mit ihrem ganzen Verlauf gelesen (etwa zehn Tage an Stunden, die Tage
   seit Beginn der Aufzeichnung und die Monate). Eine Aufzeichnung, die der
   lokale Zugang als beschäftigt meldet, wird im selben Lauf noch zweimal
   abgefragt, sodass nach dem ersten Lauf alle Zeitraum-Entitäten existieren.
   Danach werden jede Stunde zur Minute 20 die Stunden der letzten zwei Tage
   erneut gelesen, aber nur für die gebrauchten Aufzeichnungen: die der
   aktivierten Zeitraum-Entitäten und, für die Arbeitszahlen, die neun
   Energie-Aufzeichnungen; bei eingeschalteter Übernahme jede Aufzeichnung.
   Mit den Standard-Entitäten sind das an einer typischen Wärmepumpe etwa
   neun Abrufe je Stunde (etwa 20 mit eingeschalteter Übernahme, etwa 21 mit
   allen Aufzeichnungs-Entitäten aktiviert). Eine Aufzeichnung, die länger
   als anderthalb Tage nicht gelesen wurde, wird mit ihrem ganzen Verlauf
   gelesen, sobald sie wieder gebraucht wird.
   Etwa fünf Minuten nach dem Start werden die gebrauchten Aufzeichnungen
   noch einmal gelesen (außer der stündliche Lauf kommt früher): Eine
   vergangene Stunde zählt erst nach zwei Abrufen mit demselben Wert, so
   erscheint der gestrige Tag schon dann und nicht erst nach dem nächsten
   stündlichen Lauf.
   Entitäten, die nach einem Lauf hinzukommen, erhalten ihre Werte sofort aus
   dem bereits Gelesenen. Ein Lauf, der lokal nichts zu lesen hat (zum
   Beispiel nur eine *(berechnet)*-Entität aktiviert), weicht nie auf die
   Cloud aus, solange der lokale Zugang antwortet.
2. **Cloud**: nur, wenn der lokale Zugang fehlt oder nicht antwortet, und
   nur für die neun Energie-Aufzeichnungen (Wärme, Verdichter und Heizstab
   für gesamt, Heizung und Warmwasser). Die meisten Installationen haben
   keinen lokalen Zugang, deshalb werden diese Abrufe gering gehalten und
   über Stunden verteilt:
   - der Startlauf liest gestern einmal je Aufzeichnung (um sie zu finden),
     ohne zweiten Lauf fünf Minuten später;
   - jede Stunde gestern, bis es bestätigt ist (danach wie ein älterer Tag
     höchstens zweimal am Tag), nur für die gebrauchten Aufzeichnungen;
   - heute nur für eine aktivierte Entität *aktueller Monat* oder *aktuelles
     Jahr* oder bei eingeschalteter Übernahme;
   - den Verlauf (ältere Monate, Jahre und, mit der Übernahme, ältere Tage)
     höchstens vier Intervalle je stündlichem Lauf, nie im Startlauf und
     nach einer Ratenbegrenzung für den Rest des Tages nicht mehr;
   - höchstens 24 Abrufe je Lauf. Mit den Standard-Entitäten und den
     Arbeitszahlen sind das etwa neun Abrufe im Startlauf, etwa ein Dutzend
     in den ersten stündlichen Läufen und danach wenige je Stunde, deutlich
     weniger als die regulären Abrufe der Integration.

   Ohne funktionierenden lokalen Zugang wird die Cloud auch nach weiteren
   Aufzeichnungen aus der Liste des lokalen Datenports gefragt, wo die
   Anlage zeigt, wozu sie gehören: nach dem Brenner und dem eigenen Strom des
   Kessels (gesamt, Heizung und Warmwasser) an einer Anlage mit
   Energiemonitoring und einem Kessel (ein Brennerteil in den Zählern, eine
   Hybridanlage oder die Anlagenart `boiler` oder `hybrid`), nach den
   Aufzeichnungen von Kühlen, Pool, Solar und Lüftung und nach der Außen- und
   der Vorlauftemperatur, wo die Anlage den passenden Messwert zeigt, sowie
   nach der Raumtemperatur jedes Heizkreises und der Temperatur jedes
   Warmwasserkreises, die die Anlage zeigt (diese beiden werden auch über den
   lokalen Datenport gelesen). Nie für ein iCom-Gateway. Innerhalb der
   Abrufe eines Laufs wird Energie vor Temperaturen gelesen; eine dieser
   Aufzeichnungen, die mit 404 antwortet, wird einmal am Tag erneut gesucht.
   Ihre Zeitraum-Entitäten entstehen deaktiviert (der Gesamtstrom des Kessels
   folgt der Regel des Gesamtstroms). Erwartet, an keiner echten Anlage
   getestet.

   Die Pausen und Ratenbegrenzungen der Cloud gelten wie für jeden anderen
   Abruf; eine Pause oder eine Ratenbegrenzung während eines Laufs beendet
   ihn. Das Lesen der Aufzeichnungen eines ganzen Zeitraums auf einmal
   (`query=all&sampleRate=all`) wurde für ein echtes Konto abgelehnt (403),
   daher liest die Integration einen Tag, Monat oder ein Jahr je Anfrage.
3. **Zähler der Integration**: Wo keine der beiden Aufzeichnungen einen Wert
   hat, verwenden die Zeitraum-Entitäten die Änderung der eigenen
   Zähler-Entität der Integration über den Zeitraum (aus der
   Langzeitstatistik von Home Assistant). Ein Wärmezähler sinkt um die
   Wärme, die eine Abtauung zurückholt; ein Zeitraum mit Abtauungen und ohne
   erzeugte Wärme (Warmwasser an einem Tag ohne Ladung) kann daher etwas
   weniger als 0 kWh zeigen; so ergeben die Werte aller Zeiträume zusammen
   die Änderung des Zählers.

Die Aufzeichnungen werden nur für eine Anlage gelesen, die einen Messwert
anbietet, zu dem sie gehören: eine Sammlung von Energiezählern, die Starts
oder die Laufzeit der Wärmequelle oder den Kältekreis oder Verdichter einer
Wärmepumpe. Ein Raumregler, der nur die Modulation einer Wärmequelle zeigt,
erhält keine Anfragen und keine Zeitraum-Entitäten (`waiting` ist
`no_heat_source_anchor` in der Diagnose).

Eine Aufzeichnung, die mit 404 antwortet, wird einmal am Tag erneut
versucht; eine, die mit 403 antwortet, nicht vor dem nächsten Start. Eine
Aufzeichnung in einer unbekannten Einheit wird nicht verwendet. Eine
Energie-Aufzeichnung, die gar keine Einheit nennt (keine, leer oder nur
Leerzeichen), gilt als kWh und zeigt in der Diagnose `unit_assumed: kWh`;
eine Aufzeichnung, die eine frühere Version wegen fehlender Einheit
ausgelassen hat, wird einmal erneut abgefragt. Die
[Plausibilitätsgrenze](#plausibilitätsgrenze) verwirft weiterhin eine
Aufzeichnung in Wh, die ohne Einheit gesendet wird. Das Gas eines
WDDW2-Warmwasserbereiters wird nie ohne Einheit angenommen; der Solarertrag
eines iCom-Gateways ohne Einheit gilt als W (ein Tausendstel kW), mit
derselben Plausibilitätsgrenze. Eine Aufzeichnung, deren Abrufe fehlschlagen (ein
anderer Fehler, eine Antwort, die keine Aufzeichnung ist, ein Serverfehler
des lokalen Datenports), wird einmal am Tag erneut versucht (lokal nach zwei
Fehlschlägen hintereinander, wenn sie vorher geantwortet hat; Gelesenes
bleibt) und hält die anderen nie auf; eine Cloud-Aufzeichnung, die
fehlschlägt, während die anderen antworten, wird drei Stunden lang
ausgelassen. Eine lokale Antwort, in der kein Slot ein gültiger Wert ist
(kein Slot ist ein Zahlenpaar), ist ebenfalls ein fehlgeschlagener Abruf,
keine Aufzeichnung: Ihr Zustand ist `invalid`, eine Warnung nennt die
Aufzeichnung einmal, und sie wird außerdem nach jedem Start einmal erneut
gelesen, da ein Update den Messwert behoben haben kann. Eine lokale Antwort,
in der mehr als die Hälfte der Slots ungültig ist, wird mit ihren gültigen
Slots trotzdem angenommen, aber eine Warnung nennt die Aufzeichnung einmal
je Start, und die Diagnose zeigt den Anteil der letzten solchen Antwort
(`local_invalid_share`). Eine Aufzeichnung, deren ganzer Verlauf nicht
innerhalb von 30 Sekunden ankommt, wird nur mit ihren letzten zwei Tagen
gelesen. Es wird nichts gelesen, solange keine Zeitraum-Entität aktiviert,
die Übernahme aus ist und kein anderer Teil der Integration die
Aufzeichnungen braucht, außer einmal nach jedem Start, um die Aufzeichnungen
der Anlage zu finden.

Eine Aufzeichnung, die schon geantwortet hat und dann nicht mehr antwortet
(404, fehlschlagende Abrufe, Antworten ohne gültigen Wert), ohne dass eine
andere Verbindung sie seitdem liefert, behält ihre Entitäten und das bisher
Aufgezeichnete. Ein Zeitraum, den sie vollständig aufgezeichnet hat, behält
seinen Wert; ein Zeitraum, den sie nicht mehr abdeckt (ein laufender
Zeitraum, ein nicht abgeschlossener Tag), hat keinen Wert aus den
Aufzeichnungen. Dann springen die Zähler ein, wo es sie gibt, sonst ist der
Wert unbekannt. Eine Summe wie der Strom (Verdichter plus Heizstab) oder die
Umweltenergie hat dann ebenfalls keinen Wert aus den Aufzeichnungen: nie die
Summe der Teile, die noch antworten. Auch ihre Tage lassen die nicht
abgeschlossenen Tage eines solchen Teils weg. Sobald die Aufzeichnung wieder
antwortet, kommen ihre Werte zurück.

## Zeitraum-Entitäten

Für jede Aufzeichnung gibt es fünf Entitäten, zum Beispiel *Gesamt –
Erzeugte Wärme gestern (Anlagenaufzeichnung)*. Der Strom einer Betriebsart
ist die Summe ihrer Aufzeichnungen von Verdichter und Heizstab.
Standardmäßig aktiviert sind **erzeugte Wärme gesamt** und **Strom gesamt**
für alle fünf Zeiträume (gestern, aktueller Monat und Vormonat, aktuelles
Jahr und Vorjahr); alle anderen entstehen deaktiviert. Eine Installation,
die diese Entitäten schon hat, behält ihren Zustand; die Standardwerte
gelten nur für neue Entitäten.

Der Solarertrag hat zusätzlich *heute*, zum Beispiel *Solarertrag heute
(Anlagenaufzeichnung)*: der laufende Tag, so weit die Anlage ihn bisher
aufgezeichnet hat, in den Tagen der Anlage wie die anderen Zeiträume. Er ist
standardmäßig deaktiviert und nie endgültig: Er wächst im Lauf des Tages und
zeigt nach Mitternacht keinen Wert, bis die Anlage den neuen Tag
aufgezeichnet hat. Solange er aktiviert ist, wird der Tag des Solarertrags
stündlich gelesen.

Während die Wärmepumpe abtaut, holt sie Wärme zurück, meist aus dem
Warmwasser: Der Wärmezähler des Warmwassers sinkt in dieser Stunde. Die
Anlage lässt eine Stunde mit negativer Energie in ihrer Stundenaufzeichnung
aus (kein Wert für diese Stunde) und damit auch in den Tagen, die sie aus den
Stunden summiert, ihre Monatswerte verrechnen sie aber. Das aufgezeichnete
Warmwasser eines Tages ist an einem Tag mit Abtauungen daher zu hoch, und
Heizung plus Warmwasser liegt über Gesamt (an einer echten Anlage 0,1 bis
1 kWh am Tag, 4,35 kWh über zehn Tage mit 35 Abtauungen; Warmwasser über
diese Tage 11 % über den Zählern). Eine Stunde, in der die Anlage zweimal
zwischen Heizung und Warmwasser wechselt, zählt die Anlage nicht doppelt:
An dieser Anlage war Heizung plus Warmwasser in jeder Stunde mit allen drei
Werten gleich Gesamt. Die Wärme je Betriebsart wird daher zuerst aus den
Zählern genommen; diese Entitäten heißen *(berechnet)*. Die App des
Herstellers zeigt die aufgezeichnete Wärme je Betriebsart, ihre Werte für
Heizung und Warmwasser können also höher sein als diese Entitäten; Gesamt
ist gleich. Jede Energie-Entität hat ein deaktiviertes Gegenstück mit der
anderen Methode (*(berechnet)* aus den Zählern oder *(Anlagenaufzeichnung)*
von der Anlage) zum Vergleich. Ein abgeschlossener Monat verwendet den
eigenen Monatswert der Anlage, in dem Heizung plus Warmwasser gleich Gesamt
ist (siehe unten).

Attribute:

| Attribut | Bedeutung |
|---|---|
| `period_start`, `period_end` | Erster und letzter Tag des gezeigten Zeitraums, in den Tagen der Anlage |
| `source` | `local_recording`, `cloud_recording`, `local_and_cloud_recording` oder `counters` |
| `resolution` | `daily` oder `monthly` (aus welchen Werten der Zeitraum summiert wurde), `hourly` bei Zählern |
| `derived_from` | Die Aufzeichnungen oder die Zähler-Entität, aus denen der Wert kommt |
| `method` | `recording` oder `calculated`, wie im Namen |
| `counter_history_start` | Nur bei einem *(berechnet)*-Wert eines Monats oder Jahres, der vor den Statistiken des Zählers in Home Assistant beginnt: der erste Tag dieser Statistiken |
| `heat_generator` | `boiler` beim Brenner, beim eigenen Strom des Kessels und, bei einer Hybridanlage, bei der Wärme des Gateways (siehe [die Wärmepumpe einer Hybridanlage](#die-wärmepumpe-einer-hybridanlage)) |
| `calculated_electric_heater_share_percent` | Nur bei einem Strom aus den Aufzeichnungen, der die Summe aus Verdichter und Elektroheizstab ist, wenn beide im Zeitraum Daten haben und ihre Summe über 0 liegt: der Anteil des Heizstabs, Heizstab / (Verdichter + Heizstab) × 100, eine Nachkommastelle. Nicht bei einem Wert aus den Zählern, dem *(berechnet)*-Gegenstück, einem mangels Daten als 0 gezählten Heizstab (`parts_missing`) oder dem eigenen Strom des Kessels. Wird nicht im Recorder gespeichert |
| `hours_recorded`, `hours_in_day` | Nur bei *gestern* aus den Aufzeichnungen: die Stunden des Tages, die die Anlage überhaupt aufgezeichnet hat (die meisten Stunden, für die eine Energie-Aufzeichnung einen Wert hat), und die Stunden, die der Tag hat (24, oder 23 und 25 bei einer Zeitumstellung). Weniger aufgezeichnete Stunden, als der Tag hat: Die Anlage war eine Zeit lang aus oder nicht erreichbar, dem Wert fehlen diese Stunden. Wird nicht im Recorder gespeichert |
| `hours_with_value` | Nur bei *gestern* einer Energie-Aufzeichnung (keine Summe von Teilen): die Stunden dieser Aufzeichnung mit einem Wert. Weniger als `hours_recorded`: Stunden mit negativer Energie (eine Abtauung), die die Anlage ausgelassen hat, siehe oben. Wird nicht im Recorder gespeichert |
| `incomplete_days` | Nur bei einem Monat oder Jahr, der aus den Tagen der Aufzeichnungen summiert ist: wie viele seiner Tage vor heute die Anlage nur teilweise aufgezeichnet hat (weniger Stunden, als der Tag hat). Wird nicht im Recorder gespeichert |

Die eigene Strom-Aufzeichnung der Anlage (`emon/<mode>/electricity`, eine
Wärmepumpe antwortet dort mit 404) ist der Hilfsstrom des Kessels: Ihre
Zeitraum-Entitäten heißen zum Beispiel *Gesamt – Kessel-Hilfsstrom gestern
(Anlagenaufzeichnung)* (englisch *Boiler auxiliary electricity*). Die
Entitäten des Brenners behalten den Namen *Brennerenergie*.

Eine *(berechnet)*-Energie eines Monats oder Jahres summiert, was die
Statistiken der Zähler-Entität in Home Assistant enthalten, und deckt den
Zeitraum daher erst ab `counter_history_start` ab. Die Entität
*(Anlagenaufzeichnung)* liest den eigenen Verlauf der Anlage, der früher
beginnen kann; die beiden können sich daher um die Energie vor diesem Tag
unterscheiden (an einer echten Anlage 91 kWh von 1.960 kWh in diesem Jahr,
mit einem Verlauf der Zähler ab Juli). Home Assistant mischt die beiden
Quellen nicht stillschweigend: Das Attribut nennt den Beginn, und die
Aufzeichnungs-Entität ist diejenige, die den ganzen Zeitraum abdeckt. Die
Arbeitszahlen nehmen solche Zeiträume aus den Aufzeichnungen, wo die Anlage
sie anbietet.

Ein vergangener Zeitraum (gestern, Vormonat, Vorjahr) ändert sich erst,
wenn der neue Zeitraum durch einen Abruf nach seinem Ende bestätigt ist.
Kurz nach Mitternacht oder dem Monatsersten zeigt die Entität noch den
Zeitraum davor, mit seinen Daten in den Attributen. Die Werte haben keine
State-Class: Sie sind keine Zähler. Ein abgeschlossener Monat an Energie
(und damit die Monate eines Jahres) zeigt den eigenen Monatswert der
Anlage, sobald ein Abruf nach dem Monatsende ihn bestätigt hat: Anders als
die Tage verrechnet er die Abtaustunden, Heizung plus Warmwasser ist also
gleich Gesamt (an einer echten Anlage im November: Heizung 1786 +
Warmwasser 119 = gesamt 1905 kWh, während die Tage zusammen 128,72 kWh
Warmwasser ergeben). Manche Anlagen runden ältere Monatswerte auf ganze kWh.
Wo der Monatswert einen als unplausibel verworfenen Wert enthält (er
übersteigt die Tage des Monats um mindestens die Hälfte dieses Werts), wird
der Monat stattdessen aus seinen Tagen summiert. Die stündlichen Abrufe
bringen keinen Monatswert; in den ersten drei Tagen eines Monats wird eine
Energie-Aufzeichnung, deren letzter Monat noch nicht bestätigt (oder noch
nicht gemeldet ist, während der Monat davor einen bestätigten Wert hat),
deshalb jede Stunde erneut mit ihrem ganzen Verlauf gelesen, bis er es ist
(meist zweimal); bis dahin zeigt der Vormonat weiter den Monat davor. Ohne
bestätigten Monatswert nach diesen drei Tagen und für jede andere
Aufzeichnung (Starts, Laufzeit, Temperaturen) wird ein Monat aus seinen
Tagen summiert, wo sie vollständig sind. Der aktuelle Monat zeigt die Summe
seiner Tage (ein Tag mit Abtauungen so gezählt, wie die Anlage ihn
aufgezeichnet hat); fehlt ein Tag, die Summe der bekannten Tage oder den
beim Start gelesenen Monatswert der Anlage, wo dieser größer ist.

Ein Tag, den die Anlage nur teilweise aufgezeichnet hat (einige Stunden aus
oder nicht erreichbar: jeder Aufzeichnung fehlen diese Stunden), wird
trotzdem als *gestern* gezeigt, mit `hours_recorded` unter `hours_in_day`,
und zählt in seinem Monat, wie er ist (`incomplete_days`). Die Arbeitszahlen
verwenden einen solchen Tag nicht aus den Aufzeichnungen.

Ein Tag oder Monat ohne Daten (die Anlage oder das Gateway war aus,
`c = 0`) ist eine Lücke, nie eine Null: Gestern zeigt dann keinen Wert (oder
den Wert der Zähler, wo die Entität sie verwendet), ein Monat mit einem
solchen Tag verwendet den Monatswert der Anlage, und ein Monat ohne Daten
trägt nichts zu seinem Jahr bei. Die Platzhalterwerte der Anlage für solche
Slots werden verworfen.

Eine Zeitraum-Entität ohne Wert (ein Vorjahr, für das die Anlage noch keine
Daten hat, Kühlen ohne Kühlbetrieb, ein Tag, der nicht durch einen zweiten
Abruf bestätigt ist) zeigt den Zustand `unknown`. `unavailable` zeigt sie
nur, wenn sie keinen Wert hat und keine Quelle der Aufzeichnungen
angebunden ist (zum Beispiel, während die Integration entladen wird). Eine
angebundene Quelle, die nicht antwortet, etwa während eines Cloud-Ausfalls,
lässt den Zustand `unknown`; ein bereits gelesener Wert bleibt verfügbar.

## Reihen ohne lokalen Pfad: Wasserenthärter und Kessel

Einige Aufzeichnungen gibt es nur in der Cloud, unter Pfaden, die eine
Wärmepumpe nicht hat. Sie werden nur aus der Cloud gelesen (nie über den
lokalen Datenport, der keinen solchen Pfad hat) und nur für eine Anlage,
die zeigt, wozu sie gehören. Jede wird zu denselben fünf Zeitraum-Entitäten
wie jede andere Aufzeichnung, deaktiviert angelegt; ein Pfad, der nicht
antwortet (404, 403) oder in einer anderen als den unten genannten
Einheiten antwortet, ergibt gar keine Entität. An keiner anderen Anlage wird
gefragt: Eine Wärmepumpe mit Energiemonitoring (`/heatSources/emon`), ein
Raumregler und jede Anlage ohne die passenden Messwerte werden nicht nach
diesen Pfaden gefragt. Eine Wärmepumpe mit älterer Firmware ohne
`/heatSources/emon`, die einen Wärmepumpen-Messwert zeigt, zählt hier als
Kessel: Ihre drei Kesselpfade werden abgefragt (ein 404 wird gemerkt,
höchstens ein Abruf je Pfad und Tag), und eine Entität gibt es nur für einen
Pfad, der antwortet. Eine Wärmepumpe hinter einem iCom-Gateway ist die
Ausnahme (siehe
[den nächsten Abschnitt](#die-wärmepumpe-hinter-einem-icom-gateway)).

| Aufzeichnung | Abgefragt an einer Anlage mit | Angenommene Einheit | Name |
|---|---|---|---|
| `/recordings/swCircuits/sw1/sensor/water` | einem Enthärterkreis (`/swCircuits/sw1/...`) | L, m³ (angezeigt in L) | *Wasserverbrauch* |
| `/recordings/heatSources/actualCHPower` | einer Wärmequelle mit einem Messwert, zu dem eine Aufzeichnung gehört, ohne das Energiemonitoring (`/heatSources/emon`), das eine Wärmepumpe hat | kWh (in jeder Schreibweise), Wh, MWh, kBtu; kW nur hinter einem iCom-Gateway | *Heizung – Energie Kessel* |
| `/recordings/heatSources/actualDHWPower` | wie oben | wie oben | *Warmwasser – Energie Kessel* |
| `/recordings/heatSources/total/energyMonitoring/consumedEnergy` | wie oben, und einer Wärmepumpe hinter einem iCom-Gateway | wie oben; kW nur hinter einem iCom-Gateway | *Gesamt – Verbrauchte Energie* |
| `/recordings/heatSources/actualPower` | wie die Heizenergie des Kessels | wie oben | *Gesamt – Energie Kessel* (Heizung und Warmwasser zusammen: im Energie-Dashboard nicht zu den beiden addieren) |
| `/recordings/system/sensors/outdoorTemperatures/t1` | einem iCom-Gateway, das die Außentemperatur einer CAN-Anlage zeigt (`/system/sensors/outdoorTemperatures/t1`) | °C, °F (ein Mittelwert wie die andere Außentemperatur) | *Außentemperatur*, am Gerät dieses Messwerts |
| `/recordings/solarCircuits/sc1/solarYield` | jedem iCom-Gateway | kWh, Wh, MWh, kBtu, kW und W (ein Tausendstel kW); eine Antwort ohne Einheit als W | *Solarertrag*, am Gerät des Solarkreises |
| `/recordings/heatSources/hs1/sensor/electricity` | einem WDDW2-Warmwasserbereiter (er zeigt `/heatSources/hs1/sensor/electricity` oder `/heatSources/hs1/sensor/gas`) | kWh, Wh, MWh, kBtu | *Stromverbrauch* |
| `/recordings/heatSources/hs1/sensor/gas` | wie oben | als Energie kWh, Wh, MWh, kBtu (angezeigt in kWh) oder als Volumen m³, ft³ (angezeigt in m³); keine Antwort ohne Einheit | *Gasverbrauch* |
| `/recordings/dhwCircuits/dhw1/sensor/water` | wie oben | L, m³, US-Gallonen (angezeigt in L) | *Wasserverbrauch* |

Das Gas eines WDDW2 wird als Energie oder als Volumen geführt, wie seine
Antworten es nennen. Wechselt es zwischen beiden, wird seine Reihe unter
einem eigenen Schlüssel neu aufgebaut (eigene Entitäten und Statistiken,
nichts gemischt), und die Diagnose zeigt dafür `unit_changed`. Eine andere
Einheit derselben Art (zum Beispiel nachdem die Einheiten des Geräts
umgestellt wurden) wird wie üblich umgerechnet.

Eine Anlage mit einem Enthärterkreis und ohne Wärmequelle liest nur die
Wasser-Aufzeichnung. An einer Anlage mit lokalem Zugang werden die Wasser-
oder Kesselpfade in einem kurzen Cloud-Lauf nach dem lokalen Lauf abgefragt;
solange sie nicht antworten, kosten sie höchstens einen Abruf je Pfad und
Tag. Die Aufzeichnungen nehmen wie die anderen an der Übernahme in die
Statistik teil (Wasser in Litern, Energie in kWh, Gas als Volumen in m³);
für sie wird kein Zähler berechnet, daher gibt es kein
*(berechnet)*-Gegenstück.

Das Energiemonitoring (*Gesamt – Verbrauchte Energie*) antwortet mit
Stichproben der mittleren Leistung; siehe
[Stichproben der mittleren Leistung](#stichproben-der-mittleren-leistung).

Erwartet, an keiner echten Anlage getestet: Eine Antwort eines Enthärters
oder eines Kessels war bisher noch nicht zu sehen. Das Wasser und die Wärme
des Kessels für Heizung und Warmwasser sind Summen je Stunde, Tag und Monat,
wie bei der Wärmepumpe; die verbrauchte Energie und hinter einem
iCom-Gateway jede von ihnen werden als Stichproben der mittleren Leistung
gelesen (siehe
[Stichproben der mittleren Leistung](#stichproben-der-mittleren-leistung)).
Antwortet eine Anlage in einer anderen Einheit, wird die Reihe verworfen
(`unit` in der Diagnose), und ein Slot einer Summe, dessen Anzahl nicht
passt, wird nicht angenommen (`answer_count_form`), statt falsch angezeigt
zu werden. Bitte melde einen solchen Fall auf GitHub mit der Diagnose.

## Die Wärmepumpe hinter einem iCom-Gateway

Eine Wärmepumpe hinter einem iCom-Gateway zeichnet ihre Energie unter dem
Energiemonitoring auf statt unter den Pfaden einer K30- oder
K40-Wärmepumpe:

| Aufzeichnung | Name |
|---|---|
| `/recordings/heatSources/total/energyMonitoring/outputProduced` | *Gesamt – Erzeugte Wärme* |
| `/recordings/heatSources/total/energyMonitoring/compressor` | *Gesamt – Strom Verdichter* |
| `/recordings/heatSources/total/energyMonitoring/eheater` | *Gesamt – Strom Heizstab* |
| `/recordings/heatSources/total/energyMonitoring/consumedEnergy` | *Gesamt – Verbrauchte Energie* |
| Wärme minus Verdichter und Heizstab (berechnet) | *Gesamt – Umweltenergie* |

Sie werden für ein iCom-Gateway, dessen Anlagenart `heat_pump` ist (der
Wärmequellentyp `hs1/type` meldet eine Wärmepumpe, siehe
[Systemkomponenten](system-components.md)), aus der Cloud gelesen; von den
drei Kesselpfaden wird dann nur die verbrauchte Energie abgefragt. Sie
werden auch für eine iCom-Hybridanlage gelesen, deren
Wärmepumpe gemeldet ist (ein Wärmepumpentyp an einer Wärmequelle und ein
Kesseltyp an einer anderen): Die Anlagenart bleibt `hybrid`, und ihre
Kesselreihen werden wie an jedem Kessel gelesen. Eine Hybridanlage, die nur
an den Namen ihrer Ressourcen erkannt wird, liest keine Wärmepumpenreihen.
Erwartet, an keiner echten Anlage getestet. Ein iCom-Kessel, ein
iCom-Gateway, dessen Anlagenart noch nicht bekannt ist, und jedes andere
Gateway lesen genau wie bisher. Jede Aufzeichnung, die antwortet, wird zu
den fünf Zeitraum-Entitäten, und der Strom (Verdichter plus Heizstab) zu
einer eigenen Messgröße; standardmäßig aktiviert sind die erzeugte Wärme
und der Strom, wie bei einem K40. Für sie gibt es keinen Zähler der
Integration, daher kein *(berechnet)*-Gegenstück. Ein Pfad, der mit 404
antwortet, wird einmal am Tag erneut abgefragt; einer in einer anderen
Einheit als kWh (in jeder Schreibweise, zum Beispiel `KWh`), Wh, MWh, kBtu
oder kW ergibt keine Entität. Die Diagnose zeigt die Einheit, in der jede
der vier geantwortet hat, ob sie angenommen wurde oder nicht. Alle vier
werden als Stichproben der mittleren Leistung gelesen (siehe
[den nächsten Abschnitt](#stichproben-der-mittleren-leistung)).

Hat die Aufzeichnung des Elektroheizstabs in einem Zeitraum gar keine Daten
(jeder Slot ohne Anzahl), während der Verdichter welche hat, zählt der Strom
dieses Zeitraums den Heizstab als 0, und seine Zeitraum-Entität hat das
Attribut `parts_missing: [eheater]`. Ein Zeitraum ohne Verdichterdaten
bleibt ohne Wert. Das gilt nur für diesen Strom: Der Strom einer K30 oder
K40 greift stattdessen auf die Zähler zurück.

Die verbrauchte Energie ist der Strom der Wärmepumpe, wie das Gateway ihn
zählt. Sie ist eine eigene Messgröße mit ihren fünf Zeitraum-Entitäten,
standardmäßig deaktiviert, und wird nie zum Strom (Verdichter plus
Heizstab) addiert: Ob sie auch den Heizstab enthält, ist noch nicht bekannt,
daher bleiben die beiden getrennt, und nichts wird doppelt gezählt. Nimm im
Energie-Dashboard entweder *Gesamt – Strom* oder *Gesamt – Verbrauchte
Energie*, nicht beide.

Jedes iCom-Gateway (Wärmepumpe oder Kessel) wird nach dem Solarertrag des
ersten Solarkreises (`/recordings/solarCircuits/sc1/solarYield`) gefragt,
der wie das Energiemonitoring als Stichproben der mittleren Leistung gelesen
wird; dort wird auch W angenommen. Wo er antwortet, wird er zu den fünf
Zeitraum-Entitäten *Solarertrag* am Gerät des Solarkreises (deaktiviert)
und zu einer Statistik; ein 404 wird einmal am Tag erneut abgefragt. Ein
Solarertrag, den eine frühere Version nur für die Diagnose gelesen hat, wird
erneut gelesen. Werte über der Plausibilitätsgrenze werden verworfen, was
auch verwechselte W und kW abfängt. Erwartet, an keiner echten Anlage
getestet.

Verdichter und Elektroheizstab haben eigene Zeitraum-Entitäten,
*Gesamt – Strom Verdichter* und *Gesamt – Strom Heizstab*, standardmäßig
aktiviert. Auch die Umweltenergie folgt aus diesen Aufzeichnungen:
*Gesamt – Umweltenergie gestern (berechnet)* und die übrigen vier
Zeiträume, die erzeugte Wärme minus den
Strom (Verdichter plus Heizstab, ein Heizstab ganz ohne Daten im Zeitraum
wie beim Strom als 0 gezählt, mit `parts_missing`). Sie hat keinen Wert,
wenn die Differenz negativ ist oder wenn die Wärme oder der Verdichter im
Zeitraum keine Daten hat, und ist standardmäßig aktiviert. Eine vorhandene
Installation erhält diese Entitäten mit dem Update einmalig aktiviert,
außer du hast sie selbst deaktiviert.

Bestätigt an einer echten iCom-Wärmepumpe (Compress 6000 AWM,
#467): Die erzeugte Wärme und der Strom von gestern,
diesem Monat und diesem Jahr stimmten bis auf die Rundung mit den Werten
der App des Herstellers überein (zum Beispiel 40,17 kWh gegenüber 40,2
kWh Wärme gestern, 15,07 kWh gegenüber 15,1 kWh Strom gestern). Die
verbrauchte Energie hat an einer echten iCom-Wärmepumpe geantwortet, in
einer Einheit, die frühere Versionen nicht angenommen haben; die
Diagnose zeigt diese Einheit, auch wenn sie angenommen wird. Die
Umweltenergie ist aus den bestätigten Aufzeichnungen berechnet und wurde
nicht mit der App verglichen.

## Stichproben der mittleren Leistung

Das Energiemonitoring (`/recordings/heatSources/total/energyMonitoring/...`)
eines iCom-Gateways und auch die verbrauchte Energie eines Kessels hinter
einem K30- oder K40-Gateway beantworten jeden Slot als Summe `y` von `c`
Stichproben der mittleren Leistung, zum Beispiel etwa 60 je Stunde und etwa
1.440 je Tag: Ein Tag mit 420 aus 1.439 Stichproben sind 7 kWh. Die Energie
eines Slots ist der Mittelwert `y / c` mal die Stunden des Slots, gleich
welche Abtastrate: eine Stunde für eine Stunde, die Stunden des Tages für
einen Tag (23 oder 25 bei einer Zeitumstellung) und die Stunden des Monats
für einen Monat des Jahresintervalls. Ein noch laufender Slot zählt die
bisher vergangenen Stunden. Ein Slot mit `c` 0 bleibt eine Lücke. Weil der
Mittelwert eine Leistung ist, wird für diese Aufzeichnungen hinter einem
iCom-Gateway eine Leistungseinheit (kW) angenommen. Von einem K30-, K40-
oder anderen Gateway wird kW nie angenommen (auch nicht für die verbrauchte
Energie eines Kessels dort).

Hinter einem iCom-Gateway wird jede Energie-Aufzeichnung so gelesen, auch
die Wärme des Kessels für Heizung und Warmwasser (`actualCHPower`,
`actualDHWPower`), und dort wird für jede davon kW angenommen. Ein
gespeicherter Monat einer solchen Aufzeichnung, dessen Anzahl über seinen
Stunden liegt, wird im ersten Lauf korrigiert, der das iCom-Gateway kennt
(`months_corrected`). Ein K30-, K40- oder anderes Gateway liest seine
Energiesummen genau wie bisher.

Vor 0.9.3 wurden die Monate einer solchen Aufzeichnung (der
verbrauchten Energie) mit der Summe angenommen, wie sie war, bis zu etwa
60-mal zu hoch, und die Stunden und Tage nur bei einer Anzahl von bis zu 60
je Stunde. Beim Laden der Aufzeichnungen wird ein gespeicherter Monat einer
solchen Aufzeichnung, dessen Anzahl über seinen Stunden liegt (nur ein
solcher Monat wurde zu hoch gespeichert), auf den Mittelwert mal seine
Stunden korrigiert, wenn er abgeschlossen ist, und erneut gelesen, wenn er
noch läuft; die Diagnose zählt das als `months_corrected`. Vorher
gespeicherte Tage und Stunden bleiben, wie sie waren (sie weichen nur ab, wo
Stichproben fehlten). Bei eingeschalteter Übernahme wird eine Zeile der
Statistik, die aus einem solchen Monat entstanden ist, erneut übernommen,
wenn sie noch zu den zum Vergleich gehaltenen Zeilen gehört (den letzten
acht Tagen); eine ältere bleibt in der Statistik. Um sie zu ersetzen,
verwende **Übernommene Statistik löschen** in den Optionen und schalte die
Übernahme wieder ein.

## Die Wärmepumpe einer Hybridanlage

Bei einer Hybridanlage (eine Wärmepumpe zusammen mit einem Kessel) zählen
die Energie-Aufzeichnungen des Gateways (`/recordings/heatSources/emon/...`)
die Wärme des Kessels. Das Gateway führt Aufzeichnungen der Wärmepumpe unter
ihrer Wärmequelle:

| Aufzeichnung | Inhalt |
|---|---|
| `/recordings/heatSources/hs2/emon/total/outputProduced` (auch `ch`, `dhw`) | Von der Wärmepumpe erzeugte Wärme |
| `/recordings/heatSources/hs2/emon/total/compressor` (auch `ch`, `dhw`) | Strom ihres Verdichters (die Wärmepumpe einer Hybridanlage hat keinen Elektroheizstab) |

Sie werden für eine Anlage mit Brenneranteil (Brennerenergie in den Zählern
des Gateways oder ein Hybrid-Manager) abgefragt, deren Wärmepumpe eigene
Zähler unter dieser Wärmequelle meldet (zum Beispiel
`/heatSources/hs2/emon/totalConsumption`, siehe
[berechnete Werte](calculated-values.de.md)), und nur für diese Wärmequelle
(`hs2` bis `hs6`). Eine Hybridanlage ohne solche Zähler (Anlagenart
`hybrid`, siehe [Systemkomponenten](system-components.md)) wird nach denen
von `hs2` gefragt, der Wärmequelle der Wärmepumpe einer Hybridanlage; nur die
Aufzeichnungen, die antworten, werden behalten. Eine Anlage nur mit
Wärmepumpe und ein iCom-Gateway werden nie gefragt. Mit einem lokalen Zugang
werden sie wie die anderen Aufzeichnungen über den lokalen Datenport
gelesen; die Cloud wird nur nach denen gefragt, auf die der lokale Zugang
nicht antwortet. Ohne lokalen Zugang liest die Cloud sie wie die neun
Energie-Aufzeichnungen, mit denselben Grenzen, und vor ihnen, damit ihr
Verlauf (das Nachfüllen) zuerst kommt. Ein Pfad, der mit 404 antwortet, wird
gemerkt und einmal am Tag erneut abgefragt.

Ihre Zeitraum-Entitäten gibt es für den aktuellen Monat, den Vormonat und
das aktuelle Jahr, für gesamt, Heizung und Warmwasser: die Wärme der
Wärmepumpe (*Wärmepumpe – Gesamt – Erzeugte Wärme aktueller Monat
(Anlagenaufzeichnung)*), den Strom ihres Verdichters und ihre Umweltenergie
(*Wärmepumpe – Gesamt – Umweltenergie aktueller Monat (berechnet)*: Wärme
minus Strom, unbekannt, wenn negativ oder wenn eines von beiden im Zeitraum
keine Daten hat). Wärme und Strom gesamt sind standardmäßig aktiviert, der
Rest deaktiviert. Sie verwenden die ohnehin gelesenen Tage (keine Abrufe von
heute für sie). Eine Entität erscheint nur für eine Aufzeichnung, die
geantwortet hat (die Umweltenergie nur mit der Wärme und dem Verdichter
ihrer Betriebsart); eine Anlage nur mit Wärmepumpe erhält sie nie. Die
Übernahme in die Statistik nimmt die Aufzeichnungen wie die anderen (zum
Beispiel mit dem Namen *Wärmepumpe – Gesamt – Erzeugte Wärme
(Anlagenaufzeichnung)*).

Die Arbeitszahlen und die Umweltenergie der Wärmepumpe verwenden sie für
gestern, die Monate und die Jahre. Eine Hybridanlage, deren Wärmepumpe keine
eigenen Zähler meldet, erhält ihre Arbeitszahlen von gestern, der Monate und
der Jahre allein aus diesen Aufzeichnungen, sobald Wärme und Verdichter der
Betriebsart geantwortet haben (`basis: heat_pump_recordings`, siehe
[berechnete Werte](calculated-values.de.md)). An einer solchen Anlage tragen
die Zeitraum-Entitäten der Wärme des Gateways (gesamt, Heizung, Warmwasser)
das Attribut `heat_generator: boiler`, wenn die Wärmepumpe eigene Zähler
meldet oder mindestens eine Aufzeichnung unter ihrer Wärmequelle
geantwortet hat. Eine Hybridanlage ohne solche Zähler, deren
`hs2`-Aufzeichnungen nicht geantwortet haben (zum Beispiel alle mit 404),
erhält kein solches Attribut.

Die Zeitraum-Entitäten der Wärme des Gateways sind
(gesamt, Heizung, Warmwasser, auch die *(berechnet)*-Entitäten) und ihre
Statistiken an jeder erkannten Hybridanlage (ein Hybrid-Manager oder eine
Hybridanlage ist erkannt, oder die Anlagenart ist `hybrid`) nach dem Kessel
benannt, zum Beispiel *Kessel – Gesamt – Erzeugte Wärme gestern
(Anlagenaufzeichnung)* (englisch *Boiler – Total – Heat produced yesterday
(system recording)*), wie die Live-Entitäten. Unique IDs bleiben; die
Entity-IDs folgen den Namen, an einer vorhandenen Installation einmalig mit
dem Update (siehe
[Entity-IDs folgen den Namen](entities.de.md#entity-ids-follow-the-names)).

Erwartet, an keiner echten Anlage getestet: Die Pfade folgen der Liste der
Aufzeichnungen des lokalen Datenports für die Wärmequellen hs2 bis hs6; eine
Antwort einer echten Hybridanlage war bisher noch nicht zu sehen, weder mit
noch ohne eigene Zähler der Wärmepumpe (an einer echten Hybridanlage ohne
sie noch nicht bestätigt, #138). Bitte melde auf GitHub mit der Diagnose, ob
`hs2_total_heat` und `hs2_total_compressor` dort `ok` zeigen.

## Übernahme in die Statistik

**Einstellungen → Geräte & Dienste → Bosch/Buderus Home Comfort →
Konfigurieren → Anlagenaufzeichnung.** Eingeschaltet wird jede
abgeschlossene Stunde zu einer Zeile einer externen Statistik der
Integration (`bosch_buderus_heating:rec_…`, eine je Aufzeichnung und
Gateway): Energie, Starts und Laufzeit als laufende Summen, Temperaturen als
Stundenmittel. Bei der ersten Übernahme wird der Verlauf gefüllt: stündlich,
wo die Anlage noch Stunden hat, davor eine Zeile je Tag um Mitternacht und
vor dem ersten aufgezeichneten Tag eine Zeile je Monat für den Rest des
Monats.

- Nimm im Energie-Dashboard **entweder** diese Statistiken **oder** die
  Zähler-Entitäten, nicht beide: Beide zählen dieselbe Energie.
- **Kein fester Preis für diese Statistiken.** Im **Energie**-Dashboard
  bietet Home Assistant einen festen Preis (oder eine Preis-Entität) nur für
  Zähler an, die Entitäten sind. Eine übernommene externe Statistik hat diese
  Wahl nicht, daher lässt sich ihr dort kein Preis zuordnen. Wenn du Kosten
  sehen möchtest, nimm im Dashboard die Zähler-Entitäten der Integration
  statt der Statistiken (nicht beides, siehe oben).
- Eine Stunde wird übernommen, sobald sie vor mindestens 15 Minuten geendet
  hat und zwei Abrufe denselben Wert ergeben haben; die noch laufende Stunde
  wird nie übernommen. Jeder Lauf liest die letzten 48 Stunden erneut; eine
  geänderte Stunde wird ab dort erneut übernommen, sodass die Summen stimmig
  bleiben. Vor Home Assistant 2026.11 kann der Recorder einen Bereich von
  Zeilen nicht leeren: Die Zeilen werden überschrieben, und eine Stunde, die
  jetzt eine Lücke ist, erhält eine Zeile ohne Energie.
- Ein fehlgeschlagenes Schreiben wird im nächsten Lauf erneut versucht;
  nichts gilt als übernommen, bevor es an den Recorder übergeben wurde. Eine
  fehlschlagende Aufzeichnung hält weder die anderen noch die Werte der
  Entitäten auf.
- Stunden ohne Daten (`c = 0`, zum Beispiel während die Anlage aus war)
  bleiben Lücken, nie Nullen. Es wird nichts interpoliert. Dazu gehören die
  Stunden, die die Anlage wegen ihrer negativen Energie auslässt (eine
  Abtauung, siehe [Zeitraum-Entitäten](#zeitraum-entitäten)): Die
  übernommenen Stunden des Warmwassers (und Heizung plus Warmwasser gegenüber
  Gesamt) liegen um diese Energie über den Zählern, wie in den Tagen der
  Anlage.
- **Monatskorrektur.** Jeder abgeschlossene Monat an Energie in der
  Statistik endet mit dem Wert, den die Aufzeichnungs-Entität für diesen
  Monat zeigt (*Vormonat*, siehe [Zeitraum-Entitäten](#zeitraum-entitäten));
  ein Jahr ist die Summe seiner Monate und damit ebenfalls das Jahr der
  Entität. Sobald dieser Wert endgültig ist (der Monatswert der Anlage durch
  zwei gleiche Abrufe nach dem Monat bestätigt), wird die Differenz zwischen
  ihm und den für den Monat übernommenen Zeilen als **eine Zeile in der
  letzten Stunde des Monats** geschrieben (mit der eigenen Energie dieser
  Stunde, wo sie welche hat). Warmwasser hat dann zum Beispiel im November
  119 kWh statt 128,72, und Heizung plus Warmwasser ist für den Monat gleich
  Gesamt. Eine negative Korrektur erscheint als negative Stunde am letzten
  Abend des Monats. Bereits übernommene Zeilen werden dafür nie geändert.
  Einzelheiten:
  - Jede Differenz ab einem halben Hundertstel (0,005 kWh, die Auflösung der
    Werte der Anlage) wird korrigiert, gleich welcher Größe und welchen
    Vorzeichens (darunter `import_month_fix_not_needed`).
  - Die letzte Stunde des Monats (und was folgt) wartet auf den Monatswert,
    höchstens 3 Tage nach dem Monat. Mit dem lokalen Zugang ist er meist
    innerhalb von etwa zwei Stunden bestätigt; aus der Cloud gelesen kann es
    ein bis zwei Tage dauern, und die Zeilen des neuen Monats kommen erst
    dann. Es wird auch gewartet, wenn die Anlage den Monat noch nicht gemeldet
    hat, für den Monat davor aber einen bestätigten Wert hat. Ohne
    bestätigten Wert zählen die Entitäten die Tage des Monats und die
    Übernahme ebenso (`import_month_fix_unconfirmed`, solange der Wert nicht
    endgültig ist); wird der Wert der Anlage später bestätigt, während die
    letzte Zeile des Monats noch gehalten wird (8 Tage), wird der Monat mit
    ihm erneut übernommen.
  - Wo der Monatswert der Anlage einen als unplausibel verworfenen Wert
    enthält (siehe [Plausibilitätsgrenze](#plausibilitätsgrenze)), er also
    die Summe der Tage des Monats um mindestens die Hälfte dieses Werts
    übersteigt, wird der Monat aus seinen Tagen gezählt, in den Entitäten wie
    in der Statistik; fehlt ein Tag, bleibt für beide der Monatswert der
    Anlage. Enthält auch der eigene Tageswert der Anlage eine verworfene
    Stunde (der Tag bleibt innerhalb seiner Grenze), übersteigt der Monat
    seine Tage nicht, der Monatswert der Anlage bleibt also: Die Stunde
    bleibt eine Lücke in der Statistik, und die Korrektur des Monats bringt
    ihre Energie in der letzten Stunde des Monats zurück, einmal, sodass der
    Monat weiterhin der Entität entspricht. Die Diagnose zählt solche Monate
    (`import_month_doubtful`).
  - Jede Energie-Aufzeichnung, für jede Wärmequelle einschließlich der
    Wärmepumpe einer Hybridanlage und eines iCom-Gateways, lokal wie aus der
    Cloud; nicht Starts, Laufzeit oder Temperaturen.
  - **Tage:** In der Regel ist ein Tag der Statistik der Tag der Entität
    (*gestern*). Ausnahmen: Der letzte Tag eines korrigierten Monats enthält
    auch die Korrektur des Monats (die Anlage verrechnet die Abtaustunden nur
    in ihren Monaten, nicht in ihren Stunden und Tagen), Tage, die die
    Übernahme aus dem Rest eines Monats füllt (Tage ohne eigene Daten), haben
    keinen eigenen Tag, und einem Tag mit einer verworfenen Stunde, die der
    eigene Tageswert der Anlage enthält, fehlt diese Stunde (die Entität
    zeigt den Tag der Anlage).
  - Nur ein Monat, den die Übernahme ab seinem ersten Tag hat. Eine Übernahme
    beginnt beim ersten aufgezeichneten Monat der Anlage und füllt diesen
    Monat ohnehin bis zu seinem Monatswert auf (siehe oben);
    `import_month_fix_partial` sichert nur eine Übernahme ab, die innerhalb
    eines Monats begonnen hat.
  - Die Korrektur wird einmal geschrieben: Nach einem Neustart, einem
    verlorenen Speichern oder einer neuen Übernahme wird sie in derselben
    Stunde erneut geschrieben und ersetzt die frühere Zeile, nie zusätzlich.
    Ändert sich später eine Stunde des Monats oder der Wert des Monats
    (innerhalb der 8 Tage an Zeilen, die die Übernahme hält), wird der Monat
    ab dort mit einer neuen Korrektur erneut übernommen, auch wenn der Monat
    vorher keine brauchte und seine letzte Stunde keine Zeile hat.
  - Die Diagnose zählt die geschriebenen Korrekturen je Aufzeichnung
    (`import_month_corrections`, nach einer solchen Änderung erneut), ohne
    Werte.
  Eine laufende Übernahme korrigiert keine Monate, die vor dem Update auf
  diese Version geendet haben; eine neue Übernahme (ein neuer Eintrag oder
  die Übernahme zum ersten Mal oder nach dem Löschen der Statistik
  eingeschaltet) korrigiert jeden Monat des Verlaufs. So stimmen die Monate
  und die Jahre daraus für jeden so korrigierten Monat mit den Entitäten
  überein; einem Monatswert, der sich mehr als 8 Tage nach seinem Monat
  ändert, wird nicht gefolgt.
- Werte mit einem Beginn mehr als eine Stunde in der Zukunft, vor dem ersten
  aufgezeichneten Tag, unter null oder über der Plausibilitätsgrenze (90 kWh
  je Stunde für eine Wärmepumpe, 500 für einen Kessel, Tage und Monate
  entsprechend skaliert, siehe
  [Plausibilitätsgrenze](#plausibilitätsgrenze)) werden verworfen und in der
  Diagnose gezählt. Die Grenze fängt nur offensichtlichen Unsinn ab. Eine
  verworfene Stunde zählt als Lücke: Sie erhält keine Zeile, die anderen
  Stunden ihres Tages werden übernommen, und ein aus seinen Stunden
  summierter Tag wird ohne sie summiert. Ein Monat an Energie endet trotzdem
  beim Wert seiner Entität: Wo die eigenen Tages- und Monatswerte der Anlage
  die verworfene Stunde enthalten, bringt die Korrektur des Monats ihre
  Energie in der letzten Stunde des Monats zurück (siehe oben).
- Ein Tag, dessen Stunden sich bei einer Zeitumstellung nicht zuordnen
  lassen, wird als ein Tag übernommen.
- Ausschalten der Übernahme behält das Übernommene; erneutes Einschalten
  macht bei der letzten übernommenen Stunde weiter.
- Ein Neuladen des Eintrags (zum Beispiel nach einer geänderten Option)
  macht ebenfalls bei der letzten übernommenen Stunde weiter: Die
  Integration speichert ihren Stand der Aufzeichnungen, wenn der Eintrag
  entladen wird. Ist dieser Stand älter als die übernommenen Zeilen (Home
  Assistant wurde ohne Speichern beendet, zum Beispiel nach einem
  Stromausfall), werden die Zeilen nach seiner letzten übernommenen Stunde
  erneut geschrieben (gezählt als `import_rows_unknown`); das erneute
  Schreiben senkt die Summe nie.
- Die Statistik-IDs werden mit einem Schlüssel dieses Home Assistant aus dem
  Gateway abgeleitet: Ein neuer Eintrag für dasselbe Gateway setzt dieselben
  Statistiken fort und schreibt den verfügbaren Verlauf erneut auf die Summe
  davor; die früheren Zeilen ab dort werden ersetzt (ein Tag, den die Anlage
  jetzt nur noch als Tag hat, hinterlässt keine Stundenzeilen).
- **Übernommene Statistik löschen** (mit einer Bestätigung) entfernt die
  übernommenen Statistiken des Eintrags und schaltet die Übernahme aus. Das
  Entfernen des Eintrags behält die übernommenen Statistiken, wie Home
  Assistant es bei jeder Statistik tut; der eigene Stand der Integration zu
  den Aufzeichnungen wird entfernt. Direkt nach dem Entfernen bietet eine
  Reparatur unter **Einstellungen → System → Reparaturen** an, sie zu
  löschen (bis zum nächsten Neustart von Home Assistant). Später richte das
  Gateway erneut ein und lösche sie in den Optionen; ein neuer Eintrag für
  dasselbe Gateway verwendet dieselben Statistiken.
- Werte, die die Anlage nicht mehr hat (nach einem Zurücksetzen oder einem
  neuen Regler), bleiben übernommen; eine bestätigte Stunde oder ein
  bestätigter Tag, den eine spätere Antwort ohne Daten meldet, behält seinen
  Wert (gezählt als `gap_after_value`).
- In einer Zeitzone, die nicht auf der vollen Stunde liegt (zum Beispiel
  Indien, Nepal, Iran, Neufundland, Zentralaustralien), wird nichts
  übernommen: Der Recorder nimmt Zeilen nur zu vollen UTC-Stunden an. Die
  Diagnose zeigt `time_zone_on_the_hour: false`; die Zeitraum-Entitäten
  arbeiten wie gewohnt.

## Anzahlen, die nicht passen

Energie, Starts und Laufzeit sind Summen mit einem Wert je Stunde (außer den
[Stichproben der mittleren Leistung](#stichproben-der-mittleren-leistung)):
Die Anzahl `c` ist 1 für eine Stunde und für einen Tag die Zahl der Stunden
mit einem Wert, höchstens die Stunden des Tages (24, oder 23 und 25 bei
einer Zeitumstellung). Ein Gateway, das stattdessen Minutenwerte liefert
(`c` 60 je Stunde, `y` die Summe der Minuten), würde etwa 60-mal zu viel
zeigen, daher wird ein Slot, dessen Anzahl nicht passt, nicht angenommen.
Es wird nichts interpoliert; der Slot bleibt eine Lücke, und die Diagnose
zählt ihn als `answer_count_form` unter den Ereignissen der Aufzeichnung.
Temperaturen sind Mittelwerte, und Volumen werden nicht beurteilt. Ein Tag
mit einer Anzahl unter den Stunden des Tages (die Anlage war einige Stunden
aus) wird angenommen, wie er ist; nur eine Anzahl über den Stunden des
Tages wird verworfen. Bitte melde eine Anlage, die `answer_count_form`
zeigt, auf GitHub mit ihrer Diagnose.

Ein Slot ohne Anzahl (`c = 0`), der trotzdem einen Wert nennt (zum Beispiel
`y = 5`), bleibt ebenfalls eine Lücke. Er wird in der Diagnose als
`answer_gap_with_value` gezählt (ein Ereignis je gelesener Antwort, die Zahl
wächst also mit jedem Abruf derselben Antwort); die üblichen Platzhalter
(`y` 0 oder 1), ein negatives `y` und noch kommende Slots werden nicht
gezählt.

An einem K30- oder K40-Gateway ist ein solcher Slot ein Wert, wie die Apps
ihn lesen: Ein Slot ohne Anzahl, dessen Summe über 1 liegt, zählt als ein
Wert je Stunde des Slots (eine Stunde, die Stunden des Tages, die Stunden
eines Monats), für die Energie, die Starts und die Laufzeiten, in der Cloud
und lokal. Eine Temperatur, eine Reihe aus Stichproben der mittleren
Leistung, die Platzhalter 0 und 1 und noch kommende Slots bleiben Lücken. Ein
solcher Slot wird weiter als `answer_gap_with_value` gezählt. Jedes andere
Gateway behält die Lücke.

Eine lokale Aufzeichnung wird Slot für Slot gelesen, wie eine
Cloud-Aufzeichnung: Ein Slot, der kein Zahlenpaar ist oder eine negative
Anzahl hat, wird ausgelassen (`answer_invalid_value`), und eine Gruppe,
deren Ende vor ihrem Beginn liegt, wird ausgelassen
(`answer_reversed_group`); die übrigen Slots und Gruppen bleiben. Eine
Antwort ohne einen einzigen gültigen Slot ist ein fehlgeschlagener Abruf
(Zustand `invalid`, siehe oben); eine, in der mehr als die Hälfte der Slots
ungültig ist, wird angenommen und einmal je Start protokolliert
(`local_invalid_share`, siehe oben). Ein anderer Aufzeichnungstyp als
`actual` verwirft die Aufzeichnung nicht, und eine Gruppe mit einer anderen
Abtastrate wird als `answer_unknown_rate` ausgelassen.

## Plausibilitätsgrenze

Ein Energiewert über der Grenze je Stunde (ein Tag das 25-Fache, ein Monat
das 745-Fache der Grenze) wird als `implausible` verworfen; eine verworfene
Stunde ist eine Lücke unter den Stunden, während ein abgeschlossener Monat
der Statistik trotzdem beim Wert seiner Entität endet (siehe
[Übernahme in die Statistik](#übernahme-in-die-statistik)). Die Grenze liegt
bei 90 kWh je Stunde für die Aufzeichnungen einer Wärmepumpe. Eine
Aufzeichnung, die einen Kessel zählt, hat 500 kWh je Stunde: die
Kessel-Aufzeichnungen (`actualCHPower`, `actualDHWPower`, die verbrauchte
Energie), ein Brennerteil und, an einem Kessel oder einer Hybridanlage
(Anlagenart), jede Energie-Aufzeichnung des Gateways selbst. Die Grenze
liegt nie unter dem 1,5-Fachen der Nennleistung, die die
Komponententabelle für die Wärmeerzeuger der Anlage kennt. Die Diagnose
zeigt die anlagenweite Grenze als `plausibility_limit_kwh_per_hour` und eine
abweichende Grenze einer Aufzeichnung unter dieser Aufzeichnung.

## Diagnose

Der Abschnitt `recordings` jedes Gateways zeigt, ohne Werte, Daten oder
Kennungen: ob die Übernahme eingeschaltet ist, den Zustand je Aufzeichnung
(`ok`, `missing`, `forbidden`, `unit`, `failed`, lokal auch `invalid`) für
lokal und Cloud, wie viele Stunden, Tage und Monate bekannt sind, wie viele
Stunden die Übernahme zurückliegt, verworfene Werte mit ihrem Grund,
Unterschiede zwischen lokal und Cloud, Tage, deren Stunden sich nicht
zuordnen ließen, die letzten Läufe (Grund, Quelle, Zahl der Abrufe und bei
einer fehlgeschlagenen Übernahme die Zahl der Aufzeichnungen) und ob der
UTC-Versatz der Anlage von der Zeitzone von Home Assistant abweicht, sowie
die Plausibilitätsgrenze je Stunde. Außerdem: `time_zone_on_the_hour`
(`false`: Die Übernahme wartet), `local_paths_read_by_days_only`
(Aufzeichnungen, deren ganzer Verlauf nicht rechtzeitig ankam) und
`cloud_paths_left_out` (Cloud-Aufzeichnungen, die nach einem
fehlgeschlagenen Abruf eine Zeit lang ausgelassen werden), und an einer
Hybridanlage `heat_pump_source` (die Wärmequelle, deren eigene
Aufzeichnungen gelesen werden, zum Beispiel `hs2`, mit ihren Aufzeichnungen
als `hs2_total_heat`, `hs2_total_compressor` und so weiter, und
`heat_pump_source_basis`: `counters` für eine Wärmepumpe mit eigenen
Zählern, `plant_kind` für eine Hybridanlage ohne sie), an einer
iCom-Wärmepumpe `icom_heat_pump: true` mit ihren Aufzeichnungen
`monitoring_total_heat`, `monitoring_total_compressor`,
`monitoring_total_eheater` und `sc1_solar_yield`, und je Aufzeichnung die
Einheit (`unit`), in der sie geantwortet hat, wenn diese Einheit nicht
angenommen wurde (für den Solarertrag und die vier Aufzeichnungen des
Energiemonitorings auch, wenn sie angenommen wurde), wie geschrieben und auf
16 Zeichen gekürzt, ausgelassen, wenn sie ein nicht druckbares Zeichen
enthält (nur die Einheit, nie ein Wert); eine wegen ihrer Einheit
ausgelassene Aufzeichnung wird erneut abgefragt, sobald eine Version diese
Einheit annimmt, und einmal, wenn eine frühere Version keine Einheit für sie
gespeichert hat; `unit_assumed: kWh` für eine Energie-Aufzeichnung, deren
letzte Antwort keine Einheit nannte (mit dem Ereignis
`answer_unit_assumed_kwh`), `unit_changed` für das Gas eines WDDW2, dessen
Art der Einheit sich geändert hat, `local_invalid_share` (über 0,5), solange
die letzte angenommene lokale Antwort mehr als die Hälfte ungültige Slots
enthielt, und das Ereignis `answer_gap_with_value` (siehe
[Anzahlen, die nicht passen](#anzahlen-die-nicht-passen)) sowie die
Ereignisse der Monatskorrektur (`import_month_corrections`,
`import_month_fix_…` und `import_month_doubtful`, siehe
[Übernahme](#übernahme-in-die-statistik)); ein Lauf meldet
`cloud_paths_left_out`, `cloud_backfill_left` und
`import_rows_not_on_the_hour`, wo sie zutreffen.

## Grenzen

- Werte werden nur gelesen, solange Home Assistant läuft; fehlende Stunden
  werden nach einem längeren Stillstand aus den Tagen gefüllt (die Anlage
  hält Stunden etwa zehn Tage lang).
- Die Tage der Zeiträume folgen der Anlage. Weicht die Zeitzone von Home
  Assistant von der der Anlage ab, zeigen die Attribute die Tage der Anlage.
  Welcher Tag aktuell ist, entscheidet die Uhr von Home Assistant in der
  Zeitzone von Home Assistant, nicht die Uhr des Gateways: Home Assistant
  führt seine Statistiken in einer Zeitzone, und eine falsch gehende Uhr des
  Gateways würde sonst Werte in die Statistik eines anderen Tages
  verschieben. Verwendet Home Assistant eine andere Zeitzone als die Anlage
  oder geht die Uhr des Gateways falsch, können Stunden um Mitternacht auf
  dem Tag davor oder danach landen; der deaktivierte Sensor
  **Uhrabweichung des Gateways (berechnet)** zeigt, wie weit die Uhr des
  Gateways abweicht.
- Mit konstruierten Antworten getestet; an einem echten iCom-Kessel oder
  einer Anlage über 60 kW noch nicht bestätigt: die Stichproben des
  Mittelwerts jeder Energie-Aufzeichnung hinter einem iCom-Gateway, der als
  0 gezählte Heizstab und die Grenze des Kessels.
- Eine Anlage mit mehr als einer Wärmequelle zeichnet je Wärmequelle unter
  Pfaden auf, die die Integration noch nicht liest. Dasselbe gilt für eine
  Anlage mit mehr als einem Enthärterkreis: Nur `sw1` wird gelesen.
