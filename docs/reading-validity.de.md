# Gültigkeit von Messwerten

Sensoren und binäre Sensoren, die einen einzelnen Messwert zeigen, zeigen ihn
nur, solange er gültig ist. Die Regel ist für beide Verbindungen gleich: Ein
Messwert bleibt drei Abfrageintervalle seiner Gruppe lang gültig, gezählt ab dem
Zeitpunkt, zu dem er empfangen wurde. Jedes Cloud-Intervall verlängert sich um
die Dauer eines Abfragezyklus, höchstens um ein Intervall, weil die nächste
Abfrage ein Intervall nach dem Ende des vorigen Zyklus beginnt. Maßgeblich ist
der längste Zyklus, seit der Messwert zuletzt empfangen wurde, einschließlich
eines noch laufenden Zyklus; so beendet ein langsamer fehlgeschlagener Zyklus
mit einem schnellen danach einen Messwert nicht wenige Sekunden vor der nächsten
Antwort.

| Cloud-Gruppe | Profil Standard | Profil Cloud-schonend |
| --- | --- | --- |
| Livewerte | 3 Minuten | 6 Minuten |
| Bedieneinstellungen, Energiezähler, Meldungen | 15 Minuten | 30 Minuten (Meldungen 15) |
| Langsame Werte | 45 Minuten | 90 Minuten |
| Stündliche Werte | 3 Stunden | 3 Stunden |
| Statische Werte wie Firmware oder Marke | keine Grenze | keine Grenze |

Stündliche Werte sind der Tarifzustand eines iCom-Gateways
(`/application/tbso/enable`, `/application/tbso/electricity/tariffID`), Listen
wie die Solar- und Lüftungscontainer ohne eigene Entität und Messwerte, deren
Antwort einen unerwarteten Typ oder eine unerwartete Einheit hat: Sie werden
einmal pro Stunde gelesen, sodass eine korrigierte Antwort einer späteren
Firmware ohne neue Suche erscheint.

Die Gruppe ist diejenige, in der der Messwert tatsächlich abgefragt wird. Lokale
Messwerte folgen auf dieselbe Weise ihren eigenen Abfrageklassen; siehe [lokale
Abfragen](local-polling.md).
Die Werte der Funk-Raumgeräte, die reihum gelesen werden (siehe
[Abfrageverhalten](request-behavior.md#radio-devices-read-in-turn)), zählen die
Runde ihres Geräts als Intervall: bei 13 Geräten drei Minuten, ihre Grenze
also neun Minuten plus die Verlängerung um die Zyklusdauer, bei mehr als 20
Geräten fünfzehn Minuten. Eine einzelne verpasste Runde beendet sie deshalb nie.

Solange eine Entität den lokalen Wert eines gepaarten Messwerts zeigt, liest die
Cloud diesen Messwert nur alle 15 Minuten (siehe
[Quellenauswahl](source-selection.de.md#cloud-abfragen-während-lokale-werte-angezeigt-werden)).
Sein Cloud-Wert bleibt dann diese 15 Minuten plus die Grenze seiner Gruppe
gültig, zum Beispiel 18 Minuten bei einem Livewert, sodass die langsamere Rate
allein ihn nie ablaufen lässt. Zeigt die Entität wieder den Cloud-Wert, zählt
die Grenze ihrer Gruppe ab diesem Moment bis zur nächsten Cloud-Abfrage, aber
nie über diese 15 Minuten plus die Grenze hinaus.

## Fehlgeschlagene Anfragen

- Gibt es für den Messwert selbst keine Antwort, bleibt der letzte gute Wert bis
  zu seiner Grenze angezeigt: Zeitüberschreitungen und Verbindungsfehler,
  Anfragelimits (429), Serverfehler (5xx), eine abgelehnte Autorisierung (401),
  eine unbrauchbare oder abgeschnittene Antwort, ein in der Antwort fehlender
  Messwert und Messwerte, die ein unterbrochener Zyklus nicht erreicht hat. Eine
  Antwort mit HTTP 408 oder 499 (die Cloud hat selbst
  nicht rechtzeitig eine Antwort bekommen) genauso: Die Abfrage wird einmal
  wiederholt (ein einzelner Messwert eines Stapels für sich allein, wenn andere
  Messwerte des Stapels antworten), und der letzte gute Wert bleibt innerhalb
  seiner Grenze angezeigt; die Klimageräte und Wallboxen halten ihn ebenfalls.
  Ein HTTP 409 für einen Wert des variablen Tarifs
  (`/system/variableTariff/...`) behält ebenfalls den letzten Wert, ohne
  Wiederholung. Ein HTTP 200, dessen Text-, Gleitkomma- oder Ganzzahlwert null
  ist (auch ein boolescher Wert oder ein Wert einer Antwort ohne Typ), zählt als in der Antwort fehlender Messwert, solange ein guter Wert
  gespeichert ist: Er ersetzt diesen Wert nicht, sodass zum Beispiel die
  Warmwasserentität nicht sofort nicht verfügbar wird. Dasselbe gilt
  für eine Antwort ganz ohne Wert für einen Messwert, der einen hatte
  (ein leeres Objekt oder eines nur mit Verweisen): Der Messwert bleibt in
  seiner Abfrage und zeigt die nächste normale Antwort.
- Ein fehlerhafter Teil einer Antwort macht nur sich selbst ungültig. Ein Eintrag einer Stapelantwort, der kein Objekt ist,
  beantwortet keinen Messwert: Die Messwerte, die er beantwortet hätte, zählen
  als in der Antwort fehlend, die übrigen werden wie gewohnt gelesen. Innerhalb
  eines Messwerts zählen ein Typ, der kein Text ist, Werte in einer anderen Form
  als einer Liste oder einem Objekt und ein Verweis, dessen Pfad kein gültiger
  Ressourcenpfad ist, als nicht gemeldet; der Wert und die übrigen Verweise
  bleiben.
- Eine Zahl, die kein Messwert haben kann (`NaN`, eine
  unendliche Zahl oder eine ganze Zahl jenseits des Bereichs einer Dezimalzahl),
  macht nur sich selbst ungültig: Ein Wert damit zählt wie ein Nullwert (der letzte
  gute Wert bleibt), eine Grenze damit zählt als nicht gemeldet.
- Eine ausdrückliche Antwort für den Messwert beendet ihn sofort: verboten
  (403), nicht gefunden (404), nicht annehmbar (406), andere Client-Fehler (auch
  409 außerhalb des variablen Tarifs), ungültige oder nicht lesbare Daten für
  den Messwert (auch aus der anschließenden Einzelabfrage) oder ein
  unbestätigtes Schreiben. Er bleibt beendet, bis der Messwert wieder
  erfolgreich gelesen wird; eine spätere fehlgeschlagene Anfrage bringt den
  alten Wert nicht zurück.
- Ein HTTP 406 ist keine solche Antwort, wenn der ganze Stapel
  abgelehnt wird: mindestens drei Messwerte, keiner mit Daten, jeder mit 406,
  einem Serverfehler oder ohne rechtzeitige Antwort (408, 499). Das Gateway
  lehnt dann kurz als Ganzes ab, meist direkt nach einer
  Gateway-Zeitüberschreitung, und die letzten guten Werte bleiben innerhalb
  ihrer Grenze angezeigt wie nach einem Serverfehler (siehe
  [Anfrageverhalten](request-behavior.md#a-reading-that-keeps-answering-a-server-error)).
- Dasselbe gilt für eine kurze Welle von HTTP 404: ein Stapel ganz
  ohne Daten, in dem mindestens drei Messwerte, die noch einen guten Wert
  zeigen, mit 404 antworten (die übrigen mit 404, 406, einem Serverfehler oder
  ohne rechtzeitige Antwort). Das Gateway hatte für einen Moment keine Daten;
  diese Messwerte behalten ihre letzten guten Werte innerhalb ihrer Grenze. Ist
  ein Wert über seiner Grenze, beendet ihn das nächste 404 wie oben.
- Eine abgelehnte Anmeldung startet die erneute Anmeldung. Bei getrennt
  verwalteten Verbindungen stoppt die Cloud-Verbindung, und ihre Messwerte enden
  sofort, sonst enden sie an ihrer Grenze. Eine gestoppte Verbindung wird nie
  wieder angezeigt, auch nicht über lokale Werte.
- Bei einer langen Cloud-Pause laufen Messwerte deshalb spätestens nach drei
  Intervallen ab, statt mit unbekanntem Alter angezeigt zu werden.
- Mit eingeschaltetem lokalem Zugang hält ein aktueller lokaler Messwert eines
  gepaarten Messwerts den Sensor verfügbar, während der ganze Cloud-Zyklus
  fehlschlägt oder pausiert, unabhängig davon, ob **Lokale Werte für vorhandene
  Entitäten** ein- oder ausgeschaltet ist.

Ein Cloud-Zyklus startet nach 50 Sekunden keine neuen Anfragen mehr. Messwerte,
die er nicht erreicht hat, behalten ihren Wert innerhalb ihrer Grenze und werden
im nächsten Zyklus zuerst gelesen. Nach einer Zeitüberschreitung oder einem
Netzwerkfehler stoppen auch die begrenzten anschließenden Einzelabfragen, statt
auf jede einzelne zu warten. Nach einem Firmware-Update werden Messwerte, die
das Gateway nicht sofort meldet, behalten und weiter abgefragt; ihre eigenen
Antworten entscheiden, ob sie enden.

Der Ablauf wird pünktlich sichtbar: Ein Timer bewertet die betroffenen Entitäten
ohne zusätzliche Anfrage neu.

Ein Cloud-Messwert, dessen Empfangszeit mehr als eine Minute in der Zukunft
liegt, zählt nicht mehr, zum Beispiel nachdem die Systemuhr zurückgestellt
wurde. Eine kleinere Korrektur wird nicht erkannt und verlängert den Messwert um
höchstens diesen Betrag.

Welche Uhr zählt: Lokale Messwerte, Anfragepausen und die Ruhegrenze der lokalen
Fehlerliste verwenden eine Uhr, die nie springt. Die Gültigkeit von
Cloud-Messwerten, das Alter des gespeicherten Bestands (30 Tage, auch für die
ruhende Ansicht eines ausgeschalteten Cloud-Zugangs) und Zeiten wie „zuletzt
gesehen“ verwenden die Kalenderzeit von Home Assistant, weil sie einen Neustart
überstehen müssen. Eine Zeitumstellung verschiebt diese Grenzen daher um die
Größe der Umstellung; der Fall einer zurückgestellten Uhr ist wie oben
beschrieben begrenzt.

## Anzeigewerte aus mehreren Messwerten

Einige Entitäten zeigen nur Cloud-Messwerte, ohne lokale Werte, und sind keine
Bedienelemente:

- **Systemdruckstatus (berechnet)**: Der Systemdruck und seine Grenzen behalten
  jeweils ihren letzten guten Wert innerhalb ihrer Gültigkeitsgrenze;
- **Urlaubsmodus aktiv**, **Nächster Urlaub** und der Kalender
  **Urlaubszeiten**: die Urlaubsmesswerte innerhalb ihrer Gültigkeitsgrenze. Der
  Kalender bietet nur dann an, einen Urlaub anzulegen, zu ändern oder zu
  löschen, solange seine Messwerte aktuell sind und der letzte Cloud-Zyklus
  erfolgreich war;
- **Anlagenstörung**, **Aktive Störungen** und **Aktive Meldungen**: der letzte
  Störungszustand, den eine vollständige Abfrage bestätigt hat, solange spätere
  Abfragen nur keine Antwort bekommen haben, für drei Intervalle der
  Störungsliste (15 Minuten, 3 Minuten bei einer aktiven Störung, 6 im Profil
  Cloud-schonend), verlängert wie bei einem Messwert um den längsten Zyklus
  seitdem. Eine ausdrückliche Antwort für eine Störungsquelle (zum Beispiel
  403), ungültige Einträge, eine abgelehnte Anmeldung oder eine gestoppte
  Cloud-Verbindung beenden ihn sofort. In dieser Zeit wird nichts als behoben
  gemeldet und nichts Neues gemeldet.

Die Störungsquellen werden im ersten Zyklus, der nach einem solchen Fehler
antwortet, erneut gelesen, nach den übrigen Messwerten dieses Zyklus, auch wenn
sie nicht fällig sind. Eine Gateway-Zeitüberschreitung (504) pausiert sie nur
dann 15 Minuten, wenn andere Messwerte desselben Zyklus geantwortet haben: Dann
sind sie selbst langsam. Solange nichts antwortet, wird für sie nichts
zusätzlich angefragt.

## Ein kurzer Cloud-Aussetzer

Eine einzelne fehlgeschlagene Aktualisierung (ein langsamer oder nicht
verfügbarer Anmeldedienst, eine Gateway-Zeitüberschreitung, ein Serverfehler)
macht die folgenden Entitäten nicht für eine Minute `unavailable`. Für jede
Cloud-Familie gelten dieselben Regeln:

- die allgemeinen Bedienelemente (Zahlen, Auswahlen, Schalter, Programmnamen),
  die Warmwasserentität, die aktuelle Leistungszahl (COP), die Spreizung des
  Primärkreises und die berechneten Leistungszahlen;
- die Raumregler (TC100.2, CT200): der Boost-Schalter und seine Zahlen, die
  Betriebssaison, die Warmwassersensoren und die Desinfektionszeit, die
  Fensterempfindlichkeit und Ventilprobleme der Funkgeräte, die Auswahl des
  Heizprogramms und der Terminkalender. Die Entitäten der Zonen, Funkgeräte, der
  Anlage und der Heizkreise bleiben durch die Gültigkeitsgrenze oben angezeigt;
- die Klimageräte und Wallboxen eines PointT-Gateways: alle ihre Sensoren,
  Bedienelemente und der Verlauf der Wallbox;
- die zusätzlichen Cloud-Geräte der zweiten Cloud (Klimageräte,
  Warmwasserbereiter, Luftentfeuchter, Luftreiniger). Das
  90-Sekunden-Kulanzfenster einer geplanten Token-Erneuerung ist Teil dieser
  Regel (siehe unten).

Sie zeigen ihre letzten Werte weiter, solange höchstens **drei Aktualisierungen
in Folge fehlgeschlagen** sind (etwa drei Minuten bei der einminütigen
Aktualisierung) und der Ausfall vor weniger als **fünf Minuten** begann. Eine
vierte fehlgeschlagene Aktualisierung oder die fünf Minuten beenden das; die
Entitäten sind dann `unavailable` und kehren mit der ersten
Aktualisierung zurück, die antwortet. Die berechneten Werte darunter (die
aktuelle Leistungszahl, die Spreizungen von Primärkreis und Sole, die
Leistungszahlen und der Kesselwirkungsgrad) bleiben danach verfügbar, solange
ihre eigenen Eingangswerte aktuell sind, zum Beispiel über den lokalen Zugang
gelesen oder noch innerhalb ihrer Gültigkeitsgrenze, wie die Abtau- und
Aktivitätswerte. Ein Messwert, der allein fehlschlug, während die Aktualisierung
als Ganzes funktionierte, wird mit seinem letzten guten Wert angezeigt, solange
er höchstens dreimal in Folge fehlschlug und innerhalb seiner Gültigkeitsgrenze
oben liegt.

Bei den zusätzlichen Cloud-Geräten ist die Aktualisierung die Verbindung: Eine
geplante Token-Erneuerung beginnt den Ausfall, ohne einen Fehlschlag zu zählen;
eine verlorene Verbindung oder ein fehlgeschlagener Neuaufbau (keine Verbindung,
Serverfehler, Anfragelimit, Pause) zählt einen. Die Geräte behalten ihre
Verfügbarkeit und ihre letzten Messwerte unter denselben Grenzen; die erste
Nachricht der neuen Verbindung beendet den Ausfall. Eine abgelehnte Anmeldung,
ein geändertes Konto, eine gestoppte Quelle, ein abgelehntes Abonnement oder ein
unerwarteter Fehler beenden ihn sofort.

Das betrifft nur die Anzeige. Eine Änderung wird nie auf Grundlage eines
gehaltenen Werts gesendet: Sie braucht einen erfolgreichen aktuellen
Cloud-Zyklus und einen aktuellen Messwert, und die Einstellung wird direkt vor
dem Schreiben erneut vom Gateway gelesen. Solange Werte gehalten werden, wird
eine Änderung mit der üblichen Meldung abgelehnt, dass die Cloud nicht
erreichbar ist, und es wird nichts gesendet. Das gilt für jede Familie oben,
einschließlich der strukturierten Änderungen der Raumregler (Boost, Termine,
Programmauswahl) und der Befehle der Wallbox und der Klimageräte. Nach einer
abgelehnten Anmeldung, einer Anmeldung, die wiederholt werden muss, einer
gestoppten Cloud-Verbindung oder einem unerwarteten Fehler wird nichts gehalten,
und eine ausdrückliche Antwort für einen Messwert oder für die ganze Anfrage
(zum Beispiel 403 oder 404) wird nie gehalten.

Für die Raumregler, Klimageräte, Wallboxen und die zusätzlichen Cloud-Geräte
erwartet, an einer echten Anlage noch nicht beobachtet; abgedeckt ist es durch
Tests, die echte Zyklen mit simulierter Uhr durchlaufen, und durch Tests jeder
Familie.

Das Zugriffstoken wird zehn Minuten vor seinem Ablauf erneuert.
Eine Anfrage, die die Erneuerung fällig vorfindet, läuft mit dem aktuellen Token
weiter, und die Erneuerung läuft im Hintergrund; schlägt sie fehl oder ist sie
langsam, folgen die nächsten Versuche nach 30 Sekunden, jeweils verdoppelt, und
spätestens auf halbem Weg bis zum Ablauf des aktuellen Tokens. Das Refresh-Token
wird nur einmal pro Versuch vorgelegt, die Token-Anfrage hat
mindestens ihre 90 Sekunden (eine Erneuerung im Hintergrund wartet bis zu fünf
Minuten, siehe [Erneuerung der
Anmeldung](connection-recovery.md#token-erneuerung)), und ein Token, das
die Cloud abgelehnt hat, wird nie wiederverwendet. Nur in den letzten 30
Sekunden des Tokens wartet eine Anfrage auf die Erneuerung.

Die Diagnose zeigt in der `runtime` jedes Gateways `cloud_hold` (Grenzen, ob
gerade Werte gehalten werden, fehlgeschlagene Aktualisierungen in Folge,
begonnene und abgelaufene Haltephasen) und `last_failed_refresh` (Zeit,
Kategorie und je fehlgeschlagenem Messwert die Pfadvorlage, den HTTP-Status, die
Kategorie und die Anzahl; höchstens zehn Einträge, keine Kennungen). Die
Entitäten der Raumregler teilen sich den `cloud_hold` der `runtime` des
Gateways; die Klimageräte, die Wallboxen und die zusätzlichen Cloud-Geräte haben
jeweils einen eigenen `cloud_hold` in ihrem Bericht (siehe
[Diagnose](diagnostics.de.md)).

## Was bei der strengen Regel bleibt

Die Klimaentität eines Heizkreises zeigt ihre Betriebsart, ihren Sollwert und
die Raumtemperatur wie die Sensoren, solange jeder Messwert innerhalb seiner
Gültigkeitsgrenze liegt; ein fehlgeschlagener oder älterer Cloud-Zyklus allein
macht sie also nicht unverfügbar. Eine Änderung erfordert weiterhin aktuelle
Messwerte einer bereiten Cloud. Jedes Schreiben erfordert einen erfolgreichen
aktuellen Cloud-Zyklus; das gilt auch für den Schalter des Abwesenheitsmodus.
Bedienelemente und Warmwasserentitäten der allgemeinen Art folgen bei ihrer
Anzeige der Aussetzer-Regel oben. Andere Familien von Bedienelementen (Entitäten
der Raumregler, Bedienelemente von Zonen und Klimageräten, Bedienelemente der
Wallbox) werden nicht gehalten und folgen dem letzten Cloud-Zyklus.
Der Taupunkt und die Warnung bei wenig Salz folgen dem letzten
Cloud-Zyklus und ihren gespeicherten Messwerten, ohne lokale Werte. Nach einem
Neustart wird nichts als aktueller Messwert wiederhergestellt.

Die Diagnose zeigt in der `runtime` jedes Gateways die Grundgrenzen je Gruppe
als `validity_limits_seconds` und die Anzahl der Messwerte, die gerade über
ihrer Grenze liegen, als `resources_expired`.

## Tolerant gelesene Formen

Ein Messwert scheitert nicht an einer Form, die an seiner Bedeutung nichts
ändert. Das Schreiben behält seine eigenen strengen Prüfungen (Typ, gültige
Grenzen, Schrittweite und Optionen).

- Ein Dezimalwert darf auch als ganze Zahl kommen: Wo ein Messwert `floatValue`
  erwartet, zählt auch `integerValue` (Katalogpfade, Temperaturen, Laufzeiten,
  Startzähler, Werte des Wasserenthärters, Funksignal und die
  Firmware-Reparaturprüfung). Ein Text zählt nie als Zahl.
- Metadaten des falschen Typs zählen als nicht gemeldet, und der Wert bleibt:
  `minValue` oder `maxValue`, die keine endliche Zahl sind, eine
  `unitOfMeasure`, die kein Text ist, ein `writeable`, das weder ein boolescher
  Wert noch 0/1 ist, und Optionseinträge, die keine einfachen Werte sind. Ein
  `writeable`, das weder ein boolescher Wert noch 0/1 ist, macht die Ressource
  schreibgeschützt; ein Bedienelement braucht weiterhin gültige Grenzen, Einheit
  und Optionen, ein Zahlen-Bedienelement ohne gültige Grenzen wird also nicht
  angeboten. Ein Verweiseintrag ohne Pfad wird übersprungen. Die Merker `used`
  und `available` nehmen `true` und `false` in beliebiger Groß- und
  Kleinschreibung an. Die Diagnose nennt die als nicht gemeldet gelesenen Felder
  in `metadata_not_reported`, nie ihren Inhalt.
- Eine leere Einheit einer Energiesammlung ist eine fehlende, wie bei den
  Startzählern: Es gilt die bewährte Regel „keine Einheit bedeutet kWh“.
- Die Firmware-Reparatur vergleicht Einheiten in jeder geprüften Schreibweise
  (`C`, `°C`, `degC`, `ºC`), wie der Katalog.
- Die Hoch- und Niedrigpreis-Deltas des variablen Tarifs
  (`/system/variableTariff/ch|dhw/highPriceDelta|lowPriceDelta`) sind
  Temperaturdifferenzen. Ohne Einheit werden sie in Kelvin gelesen (#81).
- Ein Pfad, dessen Antwort nicht zum erwarteten Schema passt, wird einmal pro
  Stunde gelesen statt nur einmal. Eine spätere Antwort in der erwarteten Form
  ist dann ohne neue Suche bekannt; ihre Entität erscheint mit der nächsten
  Suche oder dem nächsten Neustart.
- Der Systemdruck (`/heatSources/systemPressure`) behandelt den Zustand `na`
  (nicht verfügbar) auf beiden Verbindungen als Markierung: Ein solcher Wert ist
  kein Druck und ergibt keinen Druckstatus. Ebenso, wie es die Apps tun, die
  Modulation der Primärpumpe und der Durchfluss einer Frischwasserstation
  (`/dhwCircuits/{dhw}/friwaPrimaryPumpModulation`, `volumeFlow`), die
  Pumpenmodulation eines Solarkreises (`/solarCircuits/{sc}/pumpModulation`)
  und die mittlere Luftfeuchte einer Zone
  (`/zones/{zone}/averageActualHumidity`). Bei anderen Messwerten bleibt `na`
  ein gewöhnlicher benannter Zustand.
- Schreibweisen von Einheiten: `Celsius` ist °C und `Fahrenheit` ist °F, ebenso
  `C`, `degC`, `°C`, `ºC` und `F`, `degF`, `°F`, `ºF`, auch in anderer Groß- und
  Kleinschreibung (`celsius`, `DEGC`); ein einzelnes Gradzeichen (`°` oder `º`)
  ist °C, wie es die Apps lesen; Kelvin nur als `K`. Das gilt für
  Messwerte, Einstellungen und Aufzeichnungen gleichermaßen. Eine Leistung in
  `w` oder `Watt` ist in Watt. Ein Sensor mit einer dieser Schreibweisen bekommt
  seine Einheit, Geräteklasse und Zustandsklasse.
- Eine Temperatur ohne Einheit:
  - Die gemessenen Zonentemperaturen eines Raumreglers
    (`/zones/znN/temperatureActual`, `temperatureHeatingSetpoint` und
    `nextSetpoint`) werden in °C gelesen. Eine ausdrückliche Fahrenheit-Einheit
    auf diesen Pfaden bleibt abgelehnt, da die Zonenwerte in °C angezeigt
    werden.
  - Bei einem iCom-Gateway werden die folgenden Temperaturen in °C gelesen:
    `/system/sensors/temperatures/outdoor_t1`, `supply_t1`,
    `supply_t1_setpoint`, `return` und `chimney`;
    `/heatingCircuits/hcN/roomtemperature`, `actualSupplyTemperature` (auch
    unter dem Kurznamen `actualSupplyTemp`) und `currentRoomSetpoint`;
    `/dhwCircuits/dhwN/actualTemp` und `currentSetpoint`;
    `/heatSources/actualSupplyTemperature`, `returnTemperature`,
    `additionalHeater/flowTemp` und `hsN/supplyFlowCondenserTemp`.
    Einstellungen, die geschrieben werden, behalten ihre Einheitenprüfung.
  - Jede andere Temperatur ohne Einheit bleibt ohne Einheit.

Mit konstruierten Antworten getestet; an einem echten Gateway noch nicht
bestätigt.

## Platzhalter und Plausibilitätsfenster

Manche Werte stehen für „keine Messung“ statt für einen Messwert. Sie werden als
unbekannt angezeigt (die Entität bleibt verfügbar) und liefern keinen Wert für
die Langzeitstatistik. Entitäten, Namen und ihre Standardaktivierung ändern sich
nicht. Ältere Ausreißer in der Statistik bleiben, wie sie sind.

- Bei jedem Gateway zählen nur eindeutige Platzhalter, damit keine echte Messung
  verloren geht:
  - eine Temperatur (in jeder Temperatureinheit) von -3276.8, -3276.7, 3276.7,
    3276.8, -32768 oder 32767, als ganze Zahl oder als Dezimalzahl. -3276.6 oder
    -50 °C sind Messwerte;
  - die Luftqualität einer Lüftungszone
    (`/ventilation/zoneN/maxIndoorAirQuality`) unter 0 oder 65535;
  - die Luftfeuchte einer Lüftungszone
    (`/ventilation/zoneN/maxRelativeHumidity`) außerhalb von 0 bis 100 %. 0 und
    100 sind dort Messwerte.
  Ein Zähler oder eine Leistung von 32767 ist keine Temperatur und behält ihren
  Wert.
- Bei einem iCom-Gateway (KM200, KM100, KM50, MB LAN 2 und andere, deren
  gemeldeter Gerätetyp `icom` ist) ist ein Messwert außerdem außerhalb eines
  plausiblen Bereichs unbekannt:
  - eine Temperatur außerhalb von -100 bis 200 °C (ein Fahrenheit-Wert wird
    zuerst umgerechnet). Abgas-, Schornstein- und Brennertemperaturen sind
    ausgenommen; sie können höher liegen. Eine Temperatur eines Solarkollektors
    (`collector` im Pfad) behält nur die untere Grenze, da ein Kollektor im
    Stillstand weit über 200 °C liegen kann. Eine Temperatur, deren Antwort
    ihre Zustände nennt (`state`, zum Beispiel Unterbrechung und Kurzschluss
    ihres Fühlers oder einen Wert für „aus“), hat keinen Bereich: dort sind
    nur diese Zustände unbekannt;
  - ein Prozentwert unter 0;
  - ein Druck außerhalb von 0 bis 20 bar (mbar, hPa, kPa und Pa werden
    umgerechnet).
  Andere Gateways behalten diese Werte.
- Eine Zone eines Raumreglers, die einen Zonen- oder Kommunikationsfehler meldet
  (`status` `zone error` oder `comm error`), zeigt ihre Raumtemperatur als
  unbekannt, in ihrer Klimaentität und in ihrem Raumtemperatursensor, statt
  eines möglicherweise veralteten Werts. Die Sperre ihrer Raumregelung bleibt.
  Andere Werte der Zone (Luftfeuchte, Sollwerte) bleiben angezeigt. Ohne
  Statusmesswert oder mit einem anderen Status wird die Temperatur normal
  angezeigt.
- Eine Zahl, die keine Gleitkommazahl aufnehmen kann, ist auf keiner Verbindung
  ein Messwert: NaN, unendlich oder eine ganze Zahl mit Hunderten von Stellen.
  Eine Cloud-Antwort mit einem solchen Wert wird wie eine fehlerhafte abgelehnt;
  als Grenze, Schrittweite oder Zustand zählt sie als nicht gemeldet, und der
  Wert bleibt. Eine lokale Antwort einer K40 mit einer solchen Zahl wird
  ebenfalls abgelehnt.

Mit konstruierten Antworten getestet; an einem echten Gateway noch nicht
bestätigt.
