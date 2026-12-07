# PointT hot water

<!-- site:en -->

## English

This guide describes the PointT entity included in stable **0.8.2** and
introduced in **0.8.2-beta.7** through
PR #87. The older 0.8.2-beta.6 and 0.8.1 packages do not include this entity.
The Midea/RWH water heaters released in Beta.6 use a separate device adapter.

I added one native Home Assistant water-heater entity per discovered PointT
hot-water circuit. It combines the measured water temperature, the active
setpoint reported by the appliance and the operating mode. It stays on the
existing appliance device and can be used on the device page or a dashboard.

The readings come from that circuit's `actualTemp` and `currentSetpoint`.
Missing or invalid readings remain unknown. I do not substitute the extra
hot-water target, an Eco/Comfort start temperature or another circuit's reading.
Reported Celsius, Fahrenheit and Kelvin values are converted to Home
Assistant's display unit. Since 0.9.3-beta.7 the current temperature follows the
rules of the temperature sensors: a placeholder value is unknown on every
gateway, and on an iCom gateway a value outside -100 to 200 °C is unknown as
well.

Since 0.9.3-beta.7 the readings follow the kind of hot water, named in the
attribute `hot_water_type` (`cylinder`, `friwa` or `combi`). The first
circuit (`dhw1`) is a fresh water station when the component list
(`/system/info`) has a component at place 42; otherwise the circuit's
`dhwType` decides: `COMBI` (in any case) is a combination boiler, any other
type or none a cylinder. A fresh water station shows its outlet temperature
(`outTemp`) as the current temperature; a combination boiler shows its
comfort level (`temperatureLevels/high`) as the target (since 0.9.3-beta.8
not while hot water is off; then it shows `currentSetpoint` like every other
circuit). Without that reading
(missing, invalid or a placeholder) the usual `actualTemp` or
`currentSetpoint` is shown. A cylinder shows the same readings as before;
the modes and their changes are the same for every kind. Expected, untested
on a real installation.

### Temperature control

Since 0.9.3-beta.7 the entity has a temperature control. It changes the level that
is active now: Comfort, Eco or Eco+ by the mode, in Auto or Follow heating
schedule the level of the current schedule point (`currentTemperatureLevel`),
and on a combination boiler always Comfort. It works in whole degrees within
the limits the gateway reports for that level. With °F in Home Assistant the
step is shown as 1.8 °F, and a target set in °F is written as the nearest
whole degree Celsius (125 °F becomes 52 °C), as the thermostats do. Since
0.9.3-beta.8 a target within the limits stays within them: where the
reported maximum is not a whole degree (60.8 °C) and the nearest whole degree
lies beyond it, the last whole degree within the limits is written (60 °C). A
target set in °C between two degrees is refused. While hot water is off, or the
active level is off, not reported, not writable or not in °C, the entity
offers no control, and a `water_heater.set_temperature` call is refused
without sending anything. The level is written once and confirmed by reading
it back, the same setting as its number entity under **Operate appliance**.
Since 0.9.3-beta.8 the temperature shown is the one the control writes: the
active level, also while the setpoint the appliance reports differs from it
(during extra hot water or a thermal disinfection the appliance may report
65 °C while Comfort is 52 °C). A step from the shown value therefore changes
that level as shown. Before, the reported setpoint was shown, so a step down
from 65 °C could raise Comfort to its maximum. The reported setpoint stays
available as its own sensor; without a temperature control the entity shows
it as before. A set temperature call never switches the operating mode or
starts an extra charge. On a room controller the water heater has no
temperature control; its hot water setpoint is a number entity of its own.

Where the gateway reports `currentSetpoint` itself as writable (a number in
a temperature unit with both limits), the control writes it directly, and a
**Reset hot water setpoint** button (configuration, disabled by default)
writes -1. A valid setpoint other than -1 within its limits confirms the
reset when it differs from the value before or equals the setpoint of the
active level, which the button reads in the same request (since
0.9.3-beta.8; a reading of the unchanged old value alone no longer counts as
a reset). Anything else counts as not confirmed, and nothing is sent again.
I know of no gateway that reports it as writable; both are expected,
untested on a real installation.

### Risk of scalding

After a hot water temperature above 60 °C has been confirmed (a level, the
extra hot water temperature or the current setpoint, set through an entity,
the water heater or **Operate appliance**; on a room controller its hot
water setpoint), Home Assistant shows a persistent notice about the risk
of scalding at the tap. The value stays as set. Since 0.9.3-beta.8 the notice
names it in the temperature unit of your installation, rounded to half
degrees Celsius or whole degrees Fahrenheit (145 °F is shown as 63 °C, no
longer as 62.7778 °C). A new notice of the same circuit replaces the last one; a reading alone, a refused or unconfirmed
change and changes made elsewhere show none.

### Display

Home Assistant's standard more-info dialog shows the current temperature,
the mode and, where offered, the temperature control. The target (the
level the control writes, otherwise the reported setpoint) is available as
the entity's `temperature` attribute. A standard tile can
show all three values; replace the example entity ID with the one from your
installation:

```yaml
type: tile
entity: water_heater.your_hot_water_circuit
state_content:
  - state
  - current_temperature
  - temperature
```

Tapping the tile opens the native operating-mode dialog.

On the device page, tap the hot-water entity, open **Mode** and select an
offered option. This writes immediately and confirms the result by reading it
back; there is no separate Apply button. To edit several related settings as
a draft, use **Configure > Operate appliance > Hot water** instead.
After a mode change, the active target can temporarily be unknown until the
next regular reading. A confirmed mode does not yet confirm a new target.

### Operating modes

Only understood codes actually offered by the circuit are selectable. The
labels follow the existing PointT selectors and the user's profile language.
Since 0.9.3-beta.8 a circuit that offers Off and another mode can also be
switched off and on (`water_heater.turn_off`/`turn_on`): off writes Off,
on writes the mode the circuit had before the off (kept over a restart of
Home Assistant), otherwise Auto, otherwise the first offered mode; hot water
that is not off stays as it is.
Since 0.9.3-beta.7 a mode read as `off` is Off on every gateway, so the entity
offers the listed modes again; Off is written as the gateway lists it (`Off`
before `off`), and a reading of either confirms it.

| PointT code | English | German |
| --- | --- | --- |
| `Off` | Off | Aus |
| `low` | Eco | Eco |
| `high` | Comfort | Komfort |
| `ownprogram` | Auto | Auto |
| `eco` | Eco+ | Eco+ |
| `HCprogram` | Follow heating schedule | Heizungszeitprogramm folgen |

A read-only operating mode can still be displayed. A missing current mode
makes the combined entity unavailable; a current mode that is not known
keeps it with its temperatures, shows no operation (a known code in another
case is shown as that operation) and offers none. Additional offered codes
remain accessible through the existing select entity under its own contract.
I do not infer heating activity, charging, disinfection or holiday status from
the selected operating mode or from a temperature difference.

### Requests, continuity and validation

Creating and displaying the entity uses cached discovery/polling results.
It adds no discovery paths, polling intervals or regular cloud requests.
Before a mode write, I reread and compare its value and metadata. I use the
existing serialized write transaction with mandatory read-back. A usual change
uses one preflight GET, one PUT and one confirming GET. Existing bounded
read-back retries and account pauses still apply; an uncertain result does
not resend the PUT.

Confirming a mode write does not confirm its resulting setpoint. The combined
entity therefore hides an older setpoint until a regular reading arrives.
Failed or unconfirmed mode writes leave the mode unavailable until recovery
through regular polling.

New entities can appear during polling when their required data becomes usable.
Their identity includes the exact gateway and circuit. Existing sensors,
number controls, select IDs, custom names, disabled states and device
assignments remain intact. The original mode select moves to Configuration,
where it remains available for individual use and existing automations.

Tests cover exact circuit routing, mode subsets, unknown codes, stale/invalid
readings, display units, failed writes, recovery and real Home Assistant
service/registry behavior. These are software tests with synthetic devices.
I also tested the native dialog and the tile above in Home Assistant's browser
frontend in German and English, including a mobile viewport, mode changes,
updated readings and closing with Escape.

This build then ran on a real installation with Home Assistant 2026.10.3.
The native hot-water display was checked on desktop and mobile against the
existing temperature sensors, including the read-only target and the offered
German mode labels. Existing entity identities and customizations were retained.
Auto was then changed to Off and back to Auto using the native water-heater
dialog. Both the new entity and the original mode select confirmed the
changes, and the manufacturer's app showed both Off and the restored Auto. The original operating mode was restored. A conditional, timed
restore in Home Assistant protected the test independently of the browser.
Other modes and other appliances remain covered by synthetic tests only.

<!-- site:de -->

## Deutsch

Diese Anleitung beschreibt die PointT-Entität in Stable **0.8.2**, eingeführt
mit **0.8.2-beta.7** und PR #87. Die älteren Pakete 0.8.2-beta.6 und 0.8.1
enthalten diese PointT-Entität nicht. Die Midea/RWH-Warmwassergeräte aus Beta.6
verwenden eine eigene Geräteanbindung.

Ich habe für jeden entdeckten PointT-Warmwasserkreis eine gemeinsame
Warmwasserentität ergänzt. Sie zeigt die gemessene Temperatur, den von der
Anlage gemeldeten aktuellen Sollwert und die Betriebsart. Sie bleibt beim
bisherigen Anlagengerät und lässt sich auf der Geräteseite oder in einem
Dashboard verwenden.

Die Temperaturen stammen aus `actualTemp` und `currentSetpoint` desselben
Warmwasserkreises. Fehlende oder ungültige Werte bleiben unbekannt.
Extra-Warmwasser-Sollwert, Starttemperaturen und Werte anderer Kreise dienen
nicht als Ersatz. Gemeldete Werte in Celsius, Fahrenheit und Kelvin werden in
die Anzeigeeinheit von Home Assistant umgerechnet. Seit 0.9.3-beta.7 gelten für
die Isttemperatur die Regeln der Temperatursensoren: Ein Platzhalterwert ist
auf jedem Gateway unbekannt, auf einem iCom-Gateway auch ein Wert außerhalb von
-100 bis 200 °C.

Seit 0.9.3-beta.7 richten sich die Werte nach der Art der Warmwasserbereitung,
die das Attribut `hot_water_type` nennt (`cylinder`, `friwa` oder `combi`). Der
erste Kreis (`dhw1`) ist eine Frischwasserstation, wenn die Komponentenliste
(`/system/info`) eine Komponente an Platz 42 hat; sonst entscheidet `dhwType`
des Kreises: `COMBI` (in beliebiger Schreibweise) ist ein Kombigerät, jeder
andere oder kein Typ ein Speicher. Eine Frischwasserstation zeigt ihre
Auslauftemperatur (`outTemp`) als Isttemperatur, ein Kombigerät seine
Komfortstufe (`temperatureLevels/high`) als Sollwert (seit 0.9.3-beta.8 nicht
bei ausgeschaltetem Warmwasser; dann zeigt es wie jeder andere Kreis
`currentSetpoint`). Fehlt dieser Wert (oder ist er ungültig bzw. ein
Platzhalter), erscheint wie bisher `actualTemp` bzw. `currentSetpoint`. Ein
Speicher zeigt die bisherigen Werte; Betriebsarten und ihre Änderung sind für
jede Art gleich. Erwartet, an keiner echten Anlage getestet.

### Temperaturregler

Seit 0.9.3-beta.7 hat die Entität einen Temperaturregler. Er ändert die Stufe,
die gerade gilt: Komfort, Eco oder Eco+ nach der Betriebsart, in Auto oder
„Heizungszeitprogramm folgen“ die Stufe des aktuellen Schaltpunkts
(`currentTemperatureLevel`), bei einem Kombigerät immer Komfort. Er arbeitet in
ganzen Grad innerhalb der Grenzen, die das Gateway für diese Stufe meldet. Mit
°F in Home Assistant wird der Schritt als 1,8 °F angezeigt, und ein in °F
gesetztes Ziel wird als nächstliegendes ganzes Grad Celsius geschrieben (125 °F
werden 52 °C), wie bei den Thermostaten. Seit 0.9.3-beta.8 bleibt ein Ziel
innerhalb der Grenzen auch innerhalb: Ist das gemeldete Maximum kein ganzes
Grad (60,8 °C) und liegt das nächstliegende ganze Grad darüber, wird das letzte
ganze Grad innerhalb der Grenzen geschrieben (60 °C). Ein in °C gesetztes Ziel
zwischen zwei Grad wird abgelehnt. Ist Warmwasser aus oder ist die aktive Stufe
aus, nicht gemeldet, nicht beschreibbar oder nicht in °C, bietet die Entität
keinen Regler an, und ein Aufruf von `water_heater.set_temperature` wird
abgelehnt, ohne etwas zu senden. Die Stufe wird einmal geschrieben und durch
Rücklesen bestätigt; es ist dieselbe Einstellung wie ihre Zahlenentität unter
**Anlage bedienen**. Seit 0.9.3-beta.8 zeigt die Entität die Temperatur, die
der Regler schreibt: die aktive Stufe, auch wenn der von der Anlage gemeldete
Sollwert davon abweicht (bei Extra-Warmwasser oder einer thermischen
Desinfektion meldet die Anlage etwa 65 °C, während Komfort 52 °C ist). Ein
Schritt vom angezeigten Wert ändert diese Stufe also so, wie sie angezeigt
wird. Bisher wurde der gemeldete Sollwert angezeigt, sodass ein Schritt nach
unten von 65 °C die Komfortstufe auf ihr Maximum anheben konnte. Der gemeldete
Sollwert bleibt als eigener Sensor verfügbar; ohne Temperaturregler zeigt die
Entität ihn wie bisher. Ein Temperaturbefehl schaltet nie die Betriebsart um
und startet keine Extra-Warmwasserbereitung. Bei einem Raumregler hat der
Warmwasserbereiter keinen Temperaturregler; dort ist der Warmwasser-Sollwert
eine eigene Zahlenentität.

Meldet das Gateway `currentSetpoint` selbst als beschreibbar (eine Zahl in
einer Temperatureinheit mit beiden Grenzen), schreibt der Regler direkt
diesen Wert, und eine Taste **Warmwasser-Sollwert zurücksetzen**
(Konfiguration, standardmäßig deaktiviert) schreibt -1. Eine gültige Lesung
ungleich -1 innerhalb der Grenzen bestätigt das Zurücksetzen, wenn sie sich
vom Wert davor unterscheidet oder dem Sollwert der aktiven Stufe entspricht,
den die Taste in derselben Anfrage liest (seit 0.9.3-beta.8; der unveränderte
alte Wert allein gilt nicht mehr als Zurücksetzen). Alles andere gilt als
nicht bestätigt, und es wird nichts erneut gesendet. Mir ist kein Gateway
bekannt, das den Wert als beschreibbar meldet; beides ist erwartet, an keiner
echten Anlage getestet.

### Verbrühungsgefahr

Nachdem eine Warmwassertemperatur über 60 °C bestätigt wurde (eine Stufe, die
Extra-Warmwasser-Temperatur oder der aktuelle Sollwert, gesetzt über eine
Entität, den Warmwasserbereiter oder **Anlage bedienen**; bei einem
Raumregler sein Warmwasser-Sollwert), zeigt Home Assistant eine dauerhafte
Meldung zur Verbrühungsgefahr an der Zapfstelle. Der Wert bleibt wie
eingestellt. Seit 0.9.3-beta.8 nennt die Meldung ihn in der Temperatureinheit
deiner Installation, auf halbe Grad Celsius bzw. ganze Grad Fahrenheit
gerundet (145 °F erscheinen als 63 °C, nicht mehr als 62,7778 °C). Eine neue
Meldung desselben Kreises ersetzt die letzte; eine
reine Lesung, eine abgelehnte oder unbestätigte Änderung und Änderungen an
anderer Stelle lösen keine aus.

### Anzeige

Der Standarddialog von Home Assistant zeigt Isttemperatur, Betriebsart und, wo
angeboten, den Temperaturregler. Das Ziel (die Stufe, die der Regler schreibt,
sonst der gemeldete Sollwert) steht im Attribut `temperature` der Entität zur
Verfügung. Eine normale Kachel kann alle drei Werte zeigen; ersetze die
Beispiel-Entitäts-ID durch die aus deiner Installation:

```yaml
type: tile
entity: water_heater.your_hot_water_circuit
state_content:
  - state
  - current_temperature
  - temperature
```

Ein Tippen auf die Kachel öffnet den nativen Dialog für die Betriebsart.

Tippe auf der Geräteseite auf die Warmwasserentität, öffne den Modus und wähle
eine angebotene Option. Die Änderung wird sofort geschrieben und durch
Rücklesen bestätigt; es gibt keinen eigenen Übernehmen-Knopf. Mehrere
zusammengehörige Einstellungen kannst du stattdessen unter **Konfigurieren >
Anlage bedienen > Warmwasser** als Entwurf bearbeiten. Nach einem
Betriebsartenwechsel kann der aktive Sollwert bis zum nächsten regulären Abruf
vorübergehend unbekannt sein. Eine bestätigte Betriebsart bestätigt noch keinen
neuen Sollwert.

### Betriebsarten

Auswählbar sind nur verstandene Codes, die der Kreis tatsächlich anbietet. Die
Beschriftungen folgen den bestehenden PointT-Auswahlfeldern und der Sprache des
Benutzerprofils. Seit 0.9.3-beta.8 lässt sich ein Kreis, der Aus und eine
weitere Betriebsart anbietet, auch aus- und einschalten
(`water_heater.turn_off`/`turn_on`): Aus schreibt Aus, Ein schreibt die
Betriebsart, die der Kreis vor dem Ausschalten hatte (bleibt über einen
Neustart von Home Assistant erhalten), sonst Auto, sonst die erste angebotene
Betriebsart; Warmwasser, das nicht aus ist, bleibt, wie es ist. Seit
0.9.3-beta.7 ist eine als `off` gelesene Betriebsart auf jedem Gateway Aus,
sodass die Entität die gemeldeten Betriebsarten wieder anbietet; Aus wird so
geschrieben, wie das Gateway es auflistet (`Off` vor `off`), und eine Lesung in
beiden Schreibweisen bestätigt es.

| PointT-Code | Englisch | Deutsch |
| --- | --- | --- |
| `Off` | Off | Aus |
| `low` | Eco | Eco |
| `high` | Comfort | Komfort |
| `ownprogram` | Auto | Auto |
| `eco` | Eco+ | Eco+ |
| `HCprogram` | Follow heating schedule | Heizungszeitprogramm folgen |

Eine nur lesbare Betriebsart lässt sich weiterhin anzeigen. Eine fehlende
aktuelle Betriebsart macht die gemeinsame Entität nicht verfügbar; eine
unbekannte aktuelle Betriebsart lässt sie mit ihren Temperaturen bestehen,
zeigt keine Betriebsart (ein bekannter Code in anderer Schreibweise wird als
diese Betriebsart gezeigt) und bietet keine an. Weitere angebotene Codes
bleiben über das bestehende Auswahlfeld mit seinem eigenen Vertrag erreichbar.
Aus der gewählten Betriebsart oder aus einem Temperaturunterschied leite ich
keine aktive Aufheizung, Speicherladung, Desinfektion und keinen Urlaubsstatus
ab.

### Anfragen, Fortbestand und Prüfung

Anlegen und Anzeigen der Entität nutzen die zwischengespeicherten Ergebnisse
von Discovery und Abfrage. Es kommen keine Discovery-Pfade, Abfrageintervalle
oder regelmäßigen Cloud-Anfragen hinzu. Vor dem Schreiben einer Betriebsart
lese ich ihren Wert und ihre Metadaten erneut und vergleiche sie. Ich nutze den
bestehenden, nacheinander ausgeführten Schreibvorgang mit verpflichtendem
Rücklesen. Ein üblicher Wechsel benötigt einen prüfenden GET, einen PUT und
einen bestätigenden GET. Die bestehenden begrenzten Rückleseversuche und die
Pausen des Kontos gelten weiterhin; ein unsicheres Ergebnis sendet den PUT
nicht erneut.

Die Bestätigung einer Betriebsart bestätigt nicht den daraus folgenden
Sollwert. Die gemeinsame Entität blendet deshalb einen älteren Sollwert aus,
bis ein regulärer Messwert eintrifft. Fehlgeschlagene oder unbestätigte
Schreibzugriffe auf die Betriebsart lassen die Betriebsart nicht verfügbar, bis
sie sich beim regulären Polling erholt.

Neue Entitäten können beim Polling erscheinen, sobald ihre benötigten Daten
nutzbar werden. Ihre Identität enthält das genaue Gateway und den genauen
Kreis. Bestehende Sensoren, Zahlen-Bedienelemente, IDs der Auswahlfelder,
eigene Namen, Deaktivierungen und Gerätezuordnungen bleiben erhalten. Das
ursprüngliche Auswahlfeld der Betriebsart wandert unter Konfiguration und
bleibt dort für die einzelne Verwendung und bestehende Automationen verfügbar.

Die Tests decken die genaue Zuordnung zum Kreis, Teilmengen von Betriebsarten,
unbekannte Codes, veraltete und ungültige Messwerte, Anzeigeeinheiten,
fehlgeschlagene Schreibzugriffe, Wiederherstellung sowie das echte Verhalten
von Diensten und Register in Home Assistant ab. Das sind Softwaretests mit
synthetischen Geräten. Zusätzlich habe ich den nativen Dialog und die Kachel
oben im Browser-Frontend von Home Assistant auf Deutsch und Englisch geprüft,
einschließlich einer mobilen Ansicht, Betriebsartenwechseln, aktualisierter
Werte und Schließen mit Escape.

Danach lief dieser Stand auf einer realen Anlage mit Home Assistant 2026.10.3.
Die native Warmwasseranzeige habe ich auf großem und schmalem Bildschirm mit
den vorhandenen Temperatursensoren abgeglichen, einschließlich des nur lesbaren
Sollwerts und der angebotenen deutschen Beschriftungen der Betriebsarten.
Bestehende Entitätskennungen und eigene Anpassungen blieben erhalten.
Anschließend habe ich über den nativen Warmwasserdialog von Auto auf Aus und
wieder zurück auf Auto geschaltet. Sowohl die neue Entität als auch das
ursprüngliche Auswahlfeld bestätigten die Änderungen, und die App des
Herstellers zeigte sowohl Aus als auch das wiederhergestellte Auto. Die
ursprüngliche Betriebsart ist wiederhergestellt. Eine bedingte, zeitgesteuerte
Rückstellung direkt in Home Assistant sicherte den Test unabhängig vom Browser
ab. Andere Betriebsarten und andere Anlagen sind nur durch synthetische Tests
abgedeckt.
