<!-- site:catalog -->

# Entitäten und Abfrage

<a id="new-pointt-controls-in-the-development-version"></a>

<a id="new-pointt-controls-in-beta7"></a>

## PointT-Bedienelemente

<a id="pointt-controls-in-082"></a>

Diese PointT-Entitäten sind von den unten beschriebenen Gerätefamilien der
zusätzlichen Cloud getrennt.

| Entität | Quellen im selben erkannten Kreis | Unterstützte Befehle |
| --- | --- | --- |
| Klimaentität des Heizkreises | `operationMode`, `manualRoomSetpoint`, `currentRoomSetpoint`, `temporaryRoomSetpoint`, gültige `roomtemperature` und bekannter Heizkontext; bei K30/K40 auch `cooling/operationMode` und `cooling/roomTempSetpoint` | Angebotene Betriebsarten Aus, Heizen/manuell und Auto; manueller Sollwert im manuellen Betrieb; im Auto-Betrieb ein vorübergehender Sollwert, wo der Kreis einen beschreibbaren vorübergehenden Sollwert anbietet. Bei K30/K40 zeigt ein Kühlkreis seine Kühlseite (aus, kühlen, auto, wie angeboten); ein iCom-Kreis ohne Betriebsart Aus wird mit dem Sollwert 0 ausgeschaltet ([Heizungsbedienung](heating-controls.md)) |
| Vorübergehenden Sollwert aufheben (Taste) | `temporaryRoomSetpoint`, `operationMode` | Schreibt -1, um einen aktiven vorübergehenden Sollwert im Auto-Betrieb zu beenden; auch dort, wo die gemeldeten Grenzen -1 auslassen, dann deaktiviert angelegt |
| PointT-Warmwasser | `actualTemp`, `currentSetpoint`, `operationMode`, die Temperaturstufen | Angebotene, verstandene Betriebsarten; eine Temperatursteuerung für die gerade aktive Stufe ([Warmwasser](pointt-hot-water.md#temperaturregler)) |

Die kombinierten Entitäten nutzen vorhandene Abfragedaten und bleiben am selben
Gerät der Anlage. Sie können während der Abfrage erscheinen, sobald ihre
benötigten Fähigkeiten nutzbar werden. Bestehende Zahlen- und
Auswahlentitäten behalten ihre IDs und Benutzereinstellungen; die
Bedienelemente für Heizbetriebsart, manuellen Sollwert und
Warmwasserbetriebsart wandern in die Kategorie *Konfiguration*. Zahlenwerte
werden über Eingabefelder statt Schieberegler eingestellt.

Jede Zahlenentität, die eine Temperatur enthält (Sollwerte, Stufen,
Vorlaufgrenzen, Außentemperaturschwellen, die Boost-Temperatur), hat die
Geräteklasse *Temperatur*; der Temperaturversatz des Funkgeräts eines
Raumreglers ist eine *Temperaturdifferenz*. Home Assistant zeigt diese
Einstellungen in der Temperatureinheit deiner Installation. Die Integration
rechnet die Schrittweite mit um (0,5 °C werden zu 0,9 °F) und sendet einen in
°F eingestellten Wert als nächstliegende Stufe in der Einheit des Gateways, so
wie es die Thermostate tun. Auf Installationen mit °F verwenden Automationen
und Skripte, die diese Zahlen setzen, jetzt °F-Werte; bitte prüfe sie nach dem
Update. Entity-IDs, eindeutige IDs und Aktivierung bleiben, wie sie waren.

Ein Gateway, das eine Temperatur in Fahrenheit meldet (`F`, `°F`, `ºF`),
bekommt dieselben Temperatursensoren wie eines in Celsius;
Home Assistant rechnet den Wert in die Einheit deiner Installation um, und die
Firmware-Reparaturmeldung zählt Fahrenheit nicht als unpassende Einheit.
Kelvin ist für diese Werte keine Temperatureinheit. Der manuelle und der
vorübergehende Sollwert einer Zone bleiben nur in Celsius, weil die
Zonenregler sie in Celsius schreiben.
Nur mit simulierten Werten getestet;
an einem echten Gateway mit Fahrenheit noch nicht bestätigt.

Der [Bedienungsdialog](heating-controls.md) gruppiert Einstellungen und hält
Änderungen bis zum Übernehmen als Entwurf. Einzelne Bedienelemente auf der
Geräteseite schreiben sofort.
Die [Anleitung zu PointT-Warmwasser](pointt-hot-water.md) unterscheidet den
nur lesbaren aktiven Sollwert von den getrennten Starttemperaturen für Eco,
Eco+ und Komfort.

An einer echten Installation wurden eine Änderung des manuellen Sollwerts von
19,0 auf 18,5 °C und zurück über den Bedienungsdialog und die native
Klimaentität sowie Auto zu Aus und zurück über die native Warmwasserentität
bestätigt. Beide Richtungen wurden in MyBuderus geprüft. Andere Betriebsarten,
Kreise und Geräte sind durch diese Tests nicht bestätigt.

## Veröffentlichte Gerätefamilien und Referenzbestand

<a id="published-device-families-and-reference-inventory"></a>

Das [Paket für die Midea-Klimaserie](bacon-air-conditioners.md) fügt je
erkanntem Gerät eine native Klimaentität mit den angebotenen Bedienelementen
für Betriebsart, Sollwert, Lüfter und Lamellenschwenk hinzu. Die Bestätigung
an einem echten Gerät steht noch aus.
Jedes Gerät bekommt außerdem zwei Timer-Zahlen und sechs Energiesensoren über
die Lebensdauer (die Energiesensoren standardmäßig deaktiviert, die Timer
standardmäßig aktiviert); sie sollten funktionieren, sind an einem echten
Gerät aber ungetestet.

Klimageräte, die ihr eigenes PointT-Gateway sind (Gerätetyp `rac`),
bekommen eine Klimaentität mit dem Namen des Geräts und, standardmäßig
aktiviert, Schalter für volle Leistung, Schlafmodus, Frostschutzheizung und
Luftreinigung, die Auswahl der punktuellen Luftrichtung, Ein- und
Ausschalt-Timer, den Programmschalter, die Auswahl des aktiven Programms und
die Taste zum Beenden einer vorübergehenden Übersteuerung. Der
Programmsensor je Programm (das Ziel der Aktion `set_switch_points`) ist
aktiviert, wenn das Programm beschreibbar ist. Standardmäßig deaktiviert ist
nur der Solarbetrieb: der Diagnose-Binärsensor und, wo das Gerät ihn als
beschreibbar meldet, der Schalter. Eindeutige IDs
folgen `<gateway>:airConditioning:<path>`
(`<gateway>:airConditioning:climate` für die Klimaentität,
`<gateway>:pv:enable` für den Solarzustand). Erwartet, an einer echten
Installation ungetestet; siehe
[Klimageräte an einem PointT-Gateway](pointt-air-conditioners.md).

Das [Paket für Midea/RWH-Warmwasserbereiter](bacon-water-heaters.md)
fügt je erkanntem Gerät einen nativen Warmwasserbereiter und optionale, nur
lesbare Statusanzeigen hinzu. Prüfungen an echten Geräten und weitere Aktionen
stehen noch aus.

Die [Bacon-Grundlage](bacon-connection.md) fügt für jedes ausdrücklich
ausgewählte zusätzliche Cloud-Gerät eine eigene Diagnose-Entität für die
Verbindung hinzu. Messwerte und Bedienelemente hängen vom umgesetzten
Familienadapter ab. Enthalten sind außerdem die
[Lüfter der Air-Familie](bacon-air-purifiers.md) und die
[Luftentfeuchter der Dry-Familie](bacon-dehumidifiers.md); Prüfungen an echten
Geräten stehen noch aus.

Diese Liste dokumentiert den Stand, der am 16. August 2026 an einer echten
Installation beobachtet wurde. Die Integration legt Entitäten dynamisch an,
andere Anlagen können daher mehr, weniger oder andere Entitäten bereitstellen.

`{hc}`, `{dhw}` und `{hs}` stehen für die tatsächlich erkannten Heizkreise,
Warmwasserkreise und Wärmeerzeuger. Für jeden weiteren Kreis wird die
entsprechende Namensgruppe angelegt. Die Entitäten jedes PointT-Heizungsgateways
bleiben an einem gemeinsamen Gerät der Anlage und verwenden ihre Gruppe als
Präfix des Anzeigenamens. Getrennte Cloud-Geräte und Wallboxen behalten ihre
eigenen Geräteidentitäten.

Erzeugte Gruppen- und Entitätsnamen folgen der in Home Assistant eingestellten
*Systemsprache*. Dieselbe Entität erscheint zum Beispiel auf Englisch als
*System – System type* und auf Deutsch als *Anlage – Anlagentyp*, in
anderen unterstützten Sprachen mit ihrem übersetzten Namen. Selbst vergebene
Namen wie *Obergeschoss* werden nicht übersetzt. In Home Assistant von Hand
geänderte Namen bleiben ebenfalls unverändert.

Alle Entitäts- und Gerätenamen folgen der Systemsprache, auch die Werte, die
nur der lokale Zugang liefert. Zustandstexte (zum Beispiel „Heizen“ oder
„Aus“) folgen dagegen der Sprache deines Benutzerprofils; ein Profil in einer
anderen Sprache als das System zeigt Namen und Zustände daher in zwei
Sprachen. Um die Systemsprache zu ändern, öffne Einstellungen → System →
Allgemein → Sprache; die Namen ändern sich nach einem Neustart von Home
Assistant, die Entity-IDs bleiben.

### Entity-IDs folgen den Namen

<a id="entity-ids-follow-the-names"></a>

Home Assistant bildet die Entity-ID einer neuen Entität aus Gerätenamen und
Namen und behält sie danach. Eine neue Installation bekommt die Entity-IDs
der aktuellen Namen; vor 0.9.3 behielt ein umbenanntes Bedienelement oder ein
umbenannter Messwert die Entity-ID des früheren Namens (zum Beispiel
`number.…_hc_1_boost_duration` für *Heizkreis 1 – Boost-Dauer*, jetzt
`number.…_heating_circuit_1_boost_duration`).

Eine bestehende Installation bekommt dieselben Entity-IDs einmalig beim ersten
Start mit 0.9.3 oder neuer: Jede Entität, deren Entity-ID noch genau die
ist, die Home Assistant aus ihrem früheren Namen gebildet hat (mit dem
Gerätenamen und, wo Home Assistant ihn davorgesetzt hat, dem Bereich davor
sowie mit ihrer Nummer wie `_2`), wechselt auf die Entity-ID ihres aktuellen
Namens, deaktivierte Entitäten eingeschlossen. Wo die Integration das Gerät
jetzt anders benennt, kommt der neue Gerätename mit. Der Registry-Eintrag
bleibt derselbe, Einstellungen, Bereich, Verlauf und Langzeitstatistik ziehen
also mit der Entität mit. Eine selbst gesetzte Entity-ID bleibt, ebenso eine
Entity-ID, deren neue schon eine andere Entität hat oder die schon einen
eigenen Verlauf oder eine eigene Statistik hat (zum Beispiel von einer früher
entfernten Entität; Home Assistant führt zwei Verläufe nicht zusammen). Eine
Reparaturmeldung listet jede Änderung (alt → neu) und getrennt jede Entity-ID,
die blieb, weil ihre neue belegt ist; bei mehr als 50 Einträgen kommt eine
Meldung in nummerierten Teilen. Automationen, Skripte, Dashboards und Vorlagen,
die eine alte Entity-ID verwenden, brauchen die neue. Home Assistant passt das
Energie-Dashboard bei einer geänderten Entity-ID nicht an: Wähle dort die
Energiequellen und Geräte mit geänderter Entity-ID neu aus; ihr Verlauf und
ihre Statistik bleiben erhalten.

Die Umstellung läuft einmal je Konfigurationseintrag. Entitäten, die innerhalb
von 30 Tagen nach diesem Start zurückkommen (zum Beispiel nach einem
Cloud-Ausfall), folgen ebenfalls; danach ändert sich nichts mehr.
Cloud-Messwerte, die ihren Namen erst nach 0.9.3 bekamen (vorher deaktivierte
Messwerte ohne Namen, etwa die Vorlauf-Solltemperatur eines Heizkreises)
behalten ihre Entity-ID, auch innerhalb dieser 30 Tage. Eine Entity-ID, die aus
einem Namen in einer anderen Sprache gebildet wurde als der, die Home Assistant
jetzt verwendet, bleibt, weil Home Assistant nur den Namen des letzten Starts
behält.

Der Live-Abgleich am 16. August 2026 verarbeitete alle 94 von der Referenz
angebotenen lesbaren Ressourcen ohne Parserfehler. Die endgültige Zahl der
Entitäten ist dynamisch und umfasst auch verfügbare dokumentierte Statuspfade,
die das Gateway in diesem Baum nicht anbietet.
Messwerte, Zustände, Energiezähler und Langzeitwerte, die im täglichen Betrieb
nützlich sind, sind standardmäßig aktiviert. Technische, sensible und
Sensoren, die ein Bedienelement doppeln, werden standardmäßig deaktiviert
angelegt. Auch die alltäglichen Bedienelemente sind
standardmäßig aktiviert (Boost-, Kühl- und Saisoneinstellungen, Silent-Modus,
Pool, Hybridstrategie und Tarifoptimierung, die Betriebsarten und Stufen von
iCom-Anlagen an einem EMS1- oder CAN-Bus (die Stufen der Dauerbetriebsarten
`frost`, `low` und `high` nur bei einem Kreis ohne `day` und `night`),
WDDW2, die Kamin-, Abwesenheits- und
Fenstereinstellungen des Raumreglers, Funktionen von Klimageräten, Laden an
der Wallbox); Installateur- und Experteneinstellungen (Heizkurve und
Vorlaufgrenzen, Ventilkalibrierung, hydraulischer Abgleich, Versätze,
Energiepreise und Tarifsollwerte, Lastmanagement der Wallbox) bleiben
deaktiviert. Eine bestehende Installation bekommt diese Bedienelemente mit dem
Update auf 0.9.3 einmalig aktiviert, außer du hast sie selbst deaktiviert; ist
für den Eintrag „Neu hinzugefügte Entitäten aktivieren“ ausgeschaltet, ändert
sich nichts. Unbekannte Herstellererweiterungen erscheinen nur in geschwärzten
Diagnosedaten. Zehn lesbare Blattressourcen haben absichtlich keine Entität,
weil sie private Daten, lizenzierte Inhalte oder rein interne Werte enthalten.
PointT lieferte für weitere 49 vom Gateway referenzierte Pfade HTTP 403; die
Cloud gibt deren Inhalt nicht heraus, daher können sie nicht als Entitäten
angeboten werden.

Kumulierte Energieentitäten verwenden die Zustandsklasse
`total_increasing` von Home Assistant, außer der berechneten Umweltenergie
und der erzeugten Wärme oder Kälte, die `total` verwenden. Die Umweltenergie
kann sinken, wenn die Quellzähler zu unterschiedlichen Zeiten aktualisieren.
Die erzeugte Wärme fällt kurz, während die Wärmepumpe abtaut, weil das Abtauen
dem Heizwasser Wärme entzieht; ich habe an einer echten Installation Rückgänge
von bis zu etwa 1 kWh innerhalb weniger Minuten beobachtet, über die Cloud und
den lokalen Zugang gleichermaßen. Ein solcher Rückgang darf keinen neuen
Zählerzyklus starten, und Home Assistant erfasst ihn als kleine negative
Menge: Das Energie-Dashboard kann während des Abtauens kleine negative
Stundenwerte der erzeugten Wärme zeigen. Fällt ein `total_increasing`-Zähler
nach einem Zurücksetzen oder Gerätetausch auf einen niedrigeren, nicht
negativen Wert, behandelt Home Assistant das als neuen Zählerzyklus, nicht als
negativen Verbrauch. Bei den `total`-Entitäten erscheint ein solches
Zurücksetzen als eine große negative Menge in der Langzeitstatistik und muss
dort korrigiert werden. Für jede Energiesammlung (gepaarte Zähler, die von
einem der beiden Zugänge angezeigt werden, und auch die
eigene Sammlung eines Wärmeerzeugers wie der Wärmepumpe einer Hybridanlage
sowie die Pool-Sammlung) wird ein Rückgang um mehr als 10 % innerhalb einer
Quelle erst angezeigt, wenn er 15 Minuten über mindestens drei Werte dieser
Quelle angehalten hat; kurze niedrige oder Nullwerte zählen also nie als neuer
Zählerzyklus (siehe [Quellenauswahl](source-selection.de.md#zähler)). Die
Integration verändert die Messung sonst nicht, erfasst erkannte Rückgänge aber
anonym als `energy_counter_resets_detected` in den Diagnosedaten; Rückgänge
der erzeugten Wärme während des Abtauens erscheinen getrennt als
`produced_heat_decreases_detected`.

## Bedeutung der Spalten zur Beschreibbarkeit

<a id="meaning-of-writeability-columns"></a>

- *PointT meldet beschreibbar* beschreibt nur die Metadaten der Cloud-Ressource.
  Es beweist nicht, dass Schreiben auf jeder Anlage sicher ist.
- *In HA steuerbar* beschreibt das aktuelle Verhalten der Integration. Eine
  sichere Benutzereinstellung wird nur dann als Bedienelement angeboten, wenn
  Pfad, Datentyp, Schreibkennzeichen und angebotene Enum-Optionen oder
  Zahlengrenzen einen gültigen Vertrag bilden. Verschiedene Geräte und Kreise
  können unterschiedliche Teilmengen und neue Codes anbieten.
- Die bestätigte Installation meldet 24 beschreibbare Ressourcen. Zwanzig
  davon sind als lesbare Entitäten vorhanden. Sechzehn Einstellungen haben ein
  ausdrücklich geprüftes Bedienelement in Home Assistant; administrative Werte
  bleiben gesperrt.
- Der Sensor eines Werts, der am selben Gerät auch ein
  Bedienelement hat, *(Status)* hinter seinem Namen (englisch *(state)*),
  damit beide unterscheidbar sind; seine Entity-ID und ein selbst gesetzter
  Name bleiben (siehe [Heizungsbedienung](heating-controls.md)).

## Reifegrad und Standardaktivierung

<a id="maturity-and-default-activation"></a>

| Reifegrad | Bedeutung | Darstellung in Home Assistant |
|---|---|---|
| `observed` | Im Ressourcenbaum gesehen, die Bedeutung ist aber nicht ausreichend geklärt | Eine einzelne Zahl, ein Text mit deklarierten Werten oder ein Wahr/Falsch-Wert: nur lesbarer Diagnosesensor, standardmäßig deaktiviert; alles andere: keine Entität, nur geschwärzte Diagnosedaten |
| `understood` | Typ und funktionale Bedeutung geklärt | Entität möglich; die Standardaktivierung folgt der unten beschriebenen Nutzerrelevanz |
| `verified` | Für die normale Anzeige ausreichend bestätigt | Nur lesbare Entität, standardmäßig aktiviert |
| `write_verified` | Schreiben und Rücklesen an echten Geräten bestätigt | Bedien-Entität; die Standardaktivierung folgt der Nutzerrelevanz |

Heizkreis-Betriebsart, Silent-Modus, Betriebsart des Zuheizers und maximale
Vorlauftemperatur wurden an einer echten Installation schreibend bestätigt.
Andere freigegebene Bedienelemente nutzen denselben getesteten Dienst für
Schreiben und Rücklesen und sind zusätzlich durch die aktuellen Metadaten des
Gateways eingeschränkt. Ihre einzelnen Wirkungen wurden nicht alle an echten
Geräten getestet.

Vor jeder Änderung eines Bedienelements liest die Integration diese
Einstellung noch einmal vom Gateway und prüft Wert, Grenzen, Optionen sowie
die Kennzeichen für in Gebrauch, verfügbar und beschreibbar an diesem frischen
Wert, nicht an der letzten Abfrage. Schlägt das Lesen fehl oder erlaubt es die
Änderung nicht mehr, wird nichts gesendet. Andernfalls wird genau eine Anfrage
gesendet, gefolgt vom Rücklesen, ohne automatische Wiederholung.

Die Standardaktivierung ist ausdrücklich festgelegt:

- *Aktiviert:* Temperaturen und Betriebszustände, alle verfügbaren
  Energiezähler, Starts, Betriebsstunden, TC3, Anlagendruck, der abgeleitete
  Druckstatus sowie freigegebene alltägliche Schalter, Zahlen-Bedienelemente
  und Auswahlen.
- *Deaktiviert:* Seriennummer, Gateway-ID, Land, ausführliche
  Anlageninformationen, einzelne Rohfelder des Software-Updates, technische
  Geräte- und Konfigurationswerte, das Bedienelement für die maximale
  Vorlauftemperatur auf Installateurebene und nur lesbare Sensoren, deren Wert
  bereits durch ein Bedienelement dargestellt ist.
- *Bedienelemente:* Ein Bedienelement ist aktiviert, wenn
  es zum Alltagsbetrieb gehört (eine Einstellung für die Nutzer der Anlage
  statt für Installateure, oder an einer echten Anlage bestätigt) und ein
  falscher Wert kein hohes Risiko hat. Einstellungen für Installateure und
  Fachleute, Sicherheitsfunktionen und Einstellungen mit unklarer Bedeutung
  bleiben deaktiviert: die Heizkurve und die Vorlaufgrenzen, die maximale
  Vorlauftemperatur, Ventilkalibrierung, hydraulischer Abgleich,
  Temperaturversätze, Energiepreise und Tarifsollwerte, die
  Fenster-offen-Erkennung eines Heizkreises, das Lastmanagement der Wallbox
  sowie Gerät ein/aus, Sicherheitstemperatur und Einheitensystem eines WDDW2.
  Eine bestehende Installation bekommt die neu aktivierten Bedienelemente
  einmalig mit dem Update auf 0.9.3: Nur Entitäten, die die
  Integration deaktiviert hatte, werden aktiviert, eine Entität, die du selbst
  deaktiviert hast, bleibt deaktiviert, und ist „Neu hinzugefügte Entitäten
  aktivieren“ für den Eintrag ausgeschaltet, ändert sich nichts. Ein
  Bedienelement, das du danach deaktivierst, bleibt deaktiviert.
- *Deaktiviert je nach Anlage:* Entitäten, die auf dieser Anlage nur
  eine andere wiederholen. Mit genau einem Wärmeerzeuger sind die Starts
  gesamt (`/heatSources/numberOfStarts`) und die Betriebszeit Wärmeerzeuger
  gesamt (`/heatSources/workingTime/totalSystem`) die Zähler dieses Wärmeerzeugers,
  die aktiviert bleiben. Bei einer Wärmepumpe (sie meldet einen
  Wärmepumpentyp) ohne zweiten Wärmeerzeuger oder Hybridmanager folgt der
  Brennerstatus (`/heatSources/flameStatus`) dem Verdichter. Mit einem
  zweiten Wärmeerzeuger oder bei einem Kessel bleiben sie aktiviert. Das gilt
  nur, wenn eine Entität zum ersten Mal angelegt wird: Eine bestehende
  Entität behält ihre Einstellung, aktiviert oder deaktiviert.
- *Deaktiviert, Diagnose:* Ressourcen, die die Integration noch nicht kennt.
  Jede mit einem einzelnen lesbaren Wert wird zu einem Sensor, der nach ihrem
  Pfad benannt ist: eine Zahl mit ihrer Einheit (eine unbekannte Einheit wird
  nicht angezeigt), ein Text mit deklarierten Werten als Zustand, Wahr/Falsch
  als an/aus. Ein solcher Sensor ist nie ein Bedienelement, auch wenn die
  Ressource beschreibbar ist, und braucht keine zusätzliche Anfrage. Er behält
  seine eindeutige ID, wenn eine spätere Version die Ressource kennt. Eine
  bekannte Ressource in einer Form, die ihre Regeln nicht erwarten, zeigt
  weiterhin keinen Wert, damit ihre Entität Einheit und Statistik behält.
- *Text ohne deklarierte Werte:* bei jedem Gateway in der Cloud außer einem
  iCom-Gateway (zum Beispiel einem K30/K40 oder einem MX300) und bei einem
  Raumregler (siehe [Raumregler](room-controllers.md)) zeigt ein
  deaktivierter Diagnosesensor den Text so, wie er gemeldet wird: einen
  Zeilenumbruch oder Tabulator als Leerzeichen, ohne Steuerzeichen, höchstens
  255 Zeichen (ein längerer Text zeigt seine ersten 255; ein leerer Text:
  unbekannt); an und aus (auch true und false) erscheinen übersetzt, jeder
  andere Text (etwa start, stop oder active) wie gemeldet. Ein Text unterhalb
  eines weiteren Teils seines Pfads, dessen Name schon ein anderer Wert
  desselben Kreises oder Geräts trägt, ob dieser Wert gerade lesbar ist oder
  nicht, bekommt diesen Teil davor (zum Beispiel *Thermal Disinfect – State*
  in einem Warmwasserkreis, nach dem Pfad benannt); ein Text direkt am Kreis
  oder Gerät behält seinen Namen. Ein Pfad, der ein Geheimnis, einen Code,
  eine Kennung, eine Person, Kontakt- oder Netzwerkdaten nennt, in jeder
  Schreibweise (auch klein, zusammengesetzt oder im Plural, etwa
  `userpassword`, `accessTokens`, `pincode`, `setupCode`, `accesspointid`
  oder `contactName`), bekommt keinen solchen Sensor. Ein Pfad, der auf
  einen Zustand, Status, Modus, Typ oder eine Version endet oder ein Produkt,
  Modell, einen Typ oder eine Zeitzone nennt (etwa `authState`, `simMode`
  oder `productName`), behält seinen Sensor. Die Uhr des Gateways und die
  Urlaubszeiträume haben eigene Funktionen und bekommen keinen solchen Sensor;
  bei einem iCom-Gateway bekommt solcher Text keine Entität.
- *Keine Entität:* WLAN-Netzwerknamen und -Listen, Kennungen, Lizenztext,
  Zugangsdaten, Namen, Listen, Strukturen und Konfiguration, die andere
  Funktionen speist.

Beispiel für ein vermiedenes Duplikat: *Heizkreis 1 – Manueller Sollwert* ist
als aktives Zahlen-Bedienelement vorhanden. Der zusätzliche, nur lesbare
Sensor für denselben PointT-Pfad bleibt standardmäßig deaktiviert.

Öffne eine deaktivierte Entität unter Einstellungen → Geräte & Dienste →
Entitäten, um sie zu aktivieren. Eine Entität, die du bewusst aktiviert hast,
wird durch ein Update der Integration nicht wieder deaktiviert.

*Nach einem Update:* Home Assistant übernimmt die Voreinstellung einer
Entität nur, wenn es sie zum ersten Mal einträgt. Eine Entität, die die
Integration deaktiviert angelegt hat, wird von einem Update deshalb
aktiviert, sobald ihre Voreinstellung „aktiviert“ wird, bevor die Entitäten
hinzukommen (zum Beispiel beim Leistungsbedarf der Raumregler). Das passiert
nie mit einer Entität, die du selbst deaktiviert hast, und solange „Neu
hinzugefügte Entitäten aktivieren“ in den Systemoptionen des Eintrags
ausgeschaltet ist, wird nichts aktiviert. Ein Update deaktiviert nie eine
Entität, deren Voreinstellung „deaktiviert“ wird; sie bleibt, wie sie ist.

## Abfrageregeln

<a id="polling-rules"></a>

| Gruppe | Häufigkeit | Inhalt auf der bestätigten Installation |
|---|---:|---:|
| Livewerte | 60 Sekunden | Dynamische Betriebszustände und Messwerte |
| Meldungen | normalerweise 5 Minuten; 60 Sekunden, solange eine Störung aktiv ist (cloudschonend: 120 Sekunden) | 4 zusammenfassende Entitäten, wenn unterstützt |
| Einstellungen | 5 Minuten | 19 Entitäten |
| Energie | 5 Minuten | bis zu 15 Entitäten |
| Langzeitwerte | 15 Minuten | Starts, Betriebszeiten und langsame Messwerte |
| Stündliche Werte | 1 Stunde | iCom-Tarifzustand, Listen ohne Entität, Werte mit unerwartetem Typ oder unerwarteter Einheit |
| Statisch | nur beim Start | 20 bekannte mögliche Entitäten |

Fällige Gruppen werden zu Sammelanfragen mit höchstens 30 Ressourcen
zusammengefasst. HTTP 429 pausiert weitere Anfragen vorübergehend.
Erfolgreiche Teilwerte und der letzte gültige Zustand bleiben bei teilweisen
Fehlern erhalten.

Ein gültiges, nur lesbares
`/devices/{reported-id}/productName` oder
`/heatSources/numberOfRefrigerantCircuitsInstalled` einmal je Laden der
Integration erfolgreich gelesen, mit verzögerter Wiederherstellung nach
vorübergehenden Fehlern. Bestehende Diagnosesensoren behalten ihre IDs, Namen
und Aktivierungsentscheidungen; neue unterstützte Sensoren können bei der
Wiederherstellung erscheinen. Nach einer gültigen Antwort gehören diese
Ressourcen nicht mehr zur langsamen 15/30-Minuten-Gruppe. Administrative
ergänzende Blätter legen keine Entitäten an. Die vollständige Pfadliste,
Ausnahmen und Zeiten sind in
[Anfrageverhalten und Wiederherstellung](request-behavior.md) dokumentiert.

## Optionale Anfragediagnose

<a id="optional-request-diagnostics"></a>

Die folgenden integrationsweiten Entitäten werden einmal je
Konfigurationseintrag angelegt und sind standardmäßig deaktiviert. Sie sind
keinem einzelnen Gateway zugeordnet, weil ihre Werte jedes für dieses Konto
ausgewählte Gateway umfassen.

| Entität | HA-Typ | Wert | Standard | Zusätzliche Cloud-Anfragen |
|---|---|---|:---:|:---:|
| Cloud-Anfragen gesamt | Diagnosesensor, Zustandsklasse `total` | Tatsächliche HTTP-Versuche seit dem Start der Integration | Deaktiviert | Keine |
| Cloud-Anfragen – letzte Stunde | Diagnosesensor | Tatsächliche HTTP-Versuche in gleitenden Minutenabschnitten | Deaktiviert | Keine |
| Cloud-Antwortzeit – letzte Stunde | Diagnosesensor für eine Dauer | Durchschnittliche erfolgreiche Antwortzeit; p95, Maximum, letzter Wert und Anzahl der Stichproben als Attribute | Deaktiviert | Keine |

Vor 0.9.0 hießen diese Sensoren „PointT API requests total“,
„PointT API requests – last hour“ und „PointT API response time – last
hour“. Bestehende Sensoren behalten ihre Entity-IDs (zum Beispiel
`sensor.pointt_api_requests_total`) und einen selbst gesetzten Namen; nur
neue Installationen bekommen Entity-IDs aus den neuen Namen.

Sammelabrufe, Einzelabrufe, Ersatzabrufe, Schreibvorgänge und Wiederholungen
zählt der HTTP-Transport. Eine Wiederholung ergibt daher eine weitere
Anfrage. Die vollständige, bereinigte Liste der letzten Versuche steht in den
heruntergeladenen Diagnosedaten von Home Assistant, nicht in
Entitätsattributen. Siehe [Diagnose und Anfragemetriken](diagnostics.de.md).

Diese Sensoren prüfen ihre Werte einmal pro Minute und
schreiben nur dann einen neuen Zustand, wenn sich ein angezeigter Wert
geändert hat, höchstens einmal pro Minute; die letzten Zählerstände werden
geschrieben, wenn Home Assistant stoppt. Der Beobachtungszeitpunkt und die
Zähler je Kategorie (nach Kategorie, Methode, Typ, Status und Ergebnis) werden
als Attribute angezeigt, aber nicht aufgezeichnet, was die
Datenbank deutlich kleiner hält. Der Sensor für die Anfragen gesamt beginnt
bei jedem Start der Integration wieder bei null; sein `last_reset` ist
dieser Start, damit seine Statistik den Neustart nicht als Rückgang behandelt.

## Gateway erreichbar

<a id="gateway-reachable"></a>

Jedes Gateway hat einen Diagnose-Binärsensor **Gateway erreichbar**
(Geräteklasse Konnektivität, eindeutige ID `<gateway>:gateway_reachable`).
Er ist standardmäßig aktiviert: Er zeigt nur einen
Zustand, sendet keine eigene Anfrage und schreibt nichts, wie die anderen
standardmäßig aktivierten Statussensoren. Sein Zweck ist eine Warnung, wenn
ein Gateway hängt, ohne sich darauf zu verlassen, dass andere Entitäten
`unavailable` werden.

| Zugang | An | Aus | Unbekannt |
|---|---|---|---|
| Cloud | die letzte Aktualisierung bekam Werte des Gateways | die Cloud antwortete nicht verwertbar: ein Gateway- oder PointT-Fehler, eine Zeitüberschreitung, keine Antwort oder die Schutzpause nach wiederholten Fehlern | der Anmeldedienst antwortete nicht, eine neue Anmeldung ist nötig, eine Pause wegen Anfragebegrenzung, oder der Cloud-Zugang ist gestoppt oder wird nicht verwendet |
| Lokal | der lokale Zugang ist bereit (nach einer Pause: sobald das Gateway wieder auf einen Lesevorgang antwortete) | er ist pausiert oder nicht verfügbar | er startet, braucht ein neues Token oder muss ein geändertes Zertifikat bestätigen, oder es gibt keinen lokalen Zugang |

Mit beiden Zugängen ist der Sensor an, wenn einer von beiden antwortet,
sonst aus, wenn einer von beiden nicht antwortet, sonst unbekannt. Die
Attribute `cloud` und `local` zeigen den Zustand jedes Zugangs (Cloud:
`reachable`, `not_answering`, `sign_in_unavailable`, `sign_in_required`,
`paused`, `not_in_use`; lokal: `ready`, `not_ready`, `starting`,
`certificate_changed`, `paused`, `sign_in_required` und `not_in_use`, wenn
es keinen lokalen Zugang gibt), und `cloud_failure`
die Kategorie der letzten fehlgeschlagenen Cloud-Aktualisierung, solange die
Cloud nicht antwortet. Solange ein lokaler K40/MX400-Zugang pausiert, zeigt
`local_pause_reason` den Grund: `rate_limited` (das Gateway hat um eine Pause
gebeten, HTTP 429), `service_unavailable` (ein Serverfehler), `connection`
(keine Verbindung oder keine Antwort in der Zeit) oder `failure` (alles
andere). Der Sensor wird selbst nie `unavailable`.

Er zeigt den strengen Zustand des letzten Zyklus. Andere Entitäten behalten
ihre letzten Werte über eine fehlgeschlagene Aktualisierung hinweg einige
Minuten lang (siehe
[ein kurzer Cloud-Aussetzer](reading-validity.de.md#ein-kurzer-cloud-aussetzer)); dieser
Sensor geht sofort aus, eine Automation sollte daher warten, zum Beispiel mit
`for: "00:10:00"`. Ein Anmeldedienst, der nicht antwortet, lässt ihn auf
unbekannt, nicht auf aus, weil das nichts über das Gateway aussagt.

Was die Cloud für ein Gateway meldet, das nicht antwortet: Die Werte des
Gateways kommen als Serverfehler zurück (zum Beispiel HTTP 504 für jeden Wert
einer Anfrage), oder die Anfrage läuft in eine Zeitüberschreitung; daraufhin
geht der Sensor aus. Bisher gibt es keinen Hinweis darauf, dass die Cloud für
ein hängendes Gateway weiter mit alten Werten antwortet, dieser Fall wird
daher nicht erkannt; falls er eintritt, schick die Diagnosedatei, bevor du das
Gateway neu startest.

## Lokaler Zugang: Auslastung der Lesespuren

<a id="local-access-load-of-the-read-tracks"></a>

Jedes Gateway mit einem laufenden lokalen K40/MX400-Zugang hat sechs
Diagnosesensoren, die zeigen, wie ausgelastet seine beiden Lesespuren sind:
Die **Signalspur** liest die Signale des Reglers nacheinander, die
**Datenpunktspur** alle anderen Werte.

| Sensor | Einheit | Eindeutige ID |
|---|---|---|
| **Lokaler Zugang – Signale Auslastung** | % | `<gateway>:local_signals_load` |
| **Lokaler Zugang – Signale Antwortzeit** | ms | `<gateway>:local_signals_response_time` |
| **Lokaler Zugang – Signale Leseabstand** | ms | `<gateway>:local_signals_read_spacing` |
| **Lokaler Zugang – Datenpunkte Auslastung** | % | `<gateway>:local_data_points_load` |
| **Lokaler Zugang – Datenpunkte Antwortzeit** | ms | `<gateway>:local_data_points_response_time` |
| **Lokaler Zugang – Datenpunkte Leseabstand** | ms | `<gateway>:local_data_points_read_spacing` |

- Auslastung: die Lesestarts pro Minute, die der Plan der Spur braucht
  (60 geteilt durch das Intervall jedes Werts, den sie regelmäßig liest, mit
  dem Intervall, das gerade gilt), mal die Zeit, die ein Lesevorgang die Spur
  belegt, geteilt durch die 57 Sekunden einer Minute, in denen Lesevorgänge
  starten. Ein Lesevorgang belegt seine Spur für den aktuellen Leseabstand
  oder, wenn das länger ist, für die durchschnittliche Dauer der letzten 32
  Lesevorgänge vom Start, bis Home Assistant ihr Ergebnis verarbeitet hat.
  Die Datenpunktspur darf auch den Platz der untätigen Signalspur mitnutzen;
  daher zählt für sie zusätzlich die Hälfte der Zeit, die die Signalspur frei
  lässt (siehe [lokale Abfrage](local-polling.md)). Nicht nach oben begrenzt:
  Über 100 % passt der Plan der Spur nicht mehr in die Zeit, die sie nutzen
  kann, und ihre Werte kommen später als ihr Intervall; solange die
  Latenzbremse aktiv ist, können einzelne Werte auch darunter einige Sekunden
  später kommen;
- Antwortzeit: der Durchschnitt der Gateway-Zeit der letzten 32 Lesevorgänge
  der Spur, vom Senden der Anfrage bis zur Antwort (unbekannt vor der ersten
  Antwort);
- Leseabstand: der aktuelle Abstand zwischen zwei Starts der Spur: dieser
  Durchschnitt plus die Hälfte davon, höchstens 100 ms mehr, und mindestens
  100 ms; verdoppelt, solange die Latenzbremse aktiv ist, höchstens 1 s (siehe
  [lokale Abfrage](local-polling.md)).

Gerechnet zeigt die Referenzanlage (57 Signal-Lesungen pro Minute mit 360 ms,
50 Datenpunkt-Lesungen mit 31 ms) etwa 46 % Signal-Auslastung bei 460 ms
Leseabstand und etwa 9 % Datenpunkt-Auslastung bei 100 ms. Mit den
Ende-zu-Ende-Zeiten eines üblichen Home-Assistant-Hosts ergibt eine Simulation
etwa 62 % und 21 %.

Die Sensoren sind standardmäßig deaktiviert, haben keine Attribute und senden
keine Anfrage. Sie werden einmal pro Minute berechnet und nur geschrieben,
wenn sich ihr Wert geändert hat; ein Start oder Stopp des lokalen Zugangs wird
sofort gezeigt. Sie werden angelegt, sobald ein lokaler Zugang läuft, und sind
nicht verfügbar, solange er nicht läuft; ein Gateway ohne lokalen
K40/MX400-Zugang (auch eines mit lokalem iCom-Zugang) bekommt sie nicht. Nach
dem Entfernen des lokalen Zugangs bleiben sie registriert und nicht verfügbar;
sie werden erst entfernt, wenn du es in der Reparaturmeldung
[Entitäten ohne Quelle können entfernt werden](#entities-without-a-source)
bestätigst. Die [Diagnosedaten](diagnostics.de.md) zeigen dieselben
Zahlen unter `read_load`.

## Störungen und Meldungen

<a id="faults-and-notifications"></a>

Störungsentitäten werden einmal je Gateway angelegt und werden verfügbar,
sobald mindestens eine unterstützte PointT-Quelle für aktuelle Meldungen
gefunden wird. Sie fassen die aktive Liste zusammen und legen nicht für jeden
möglichen Herstellercode eine Entität an.

| Entität | HA-Typ | Quelle | Standard | Abfrage |
|---|---|---|:---:|---:|
| Anlagenstörung | Problem-Binärsensor | `/notifications` und unterstützte Störungsressourcen von Komponenten | Aktiviert | 5 min; 60 s, solange eine Störung aktiv ist |
| Aktive Störungen | Sensor | Normalisierte Liste aktiver Störungen | Aktiviert | 5 min; 60 s, solange eine Störung aktiv ist |
| Aktive Meldungen | Sensor | Alle normalisierten aktuellen Meldungen | Aktiviert | 5 min; 60 s, solange eine Störung aktiv ist |
| Anlagenmeldungen | Ereignis-Entität | Übergänge `appeared` und `resolved` im Lebenszyklus | Aktiviert | ereignisgesteuert aus jeder Abfrage |

Warnungen und Wartungsmeldungen zählen zu **Aktive Meldungen**, schalten
**Anlagenstörung** aber nicht allein ein. Unbekannte Einstufungen werden
vorsichtshalber als Störungen behandelt. Ein fehlender Eintrag gilt erst nach
zwei vollständigen erfolgreichen Lesevorgängen als behoben; eine
Zeitüberschreitung, eine Anfragebegrenzung, ein fehlerhafter Eintrag oder eine
unvollständige Sammelantwort hebt eine bestehende Störung nie auf. Während
eines kurzen Cloud-Ausfalls behalten die Entitäten den zuletzt bestätigten
Zustand für begrenzte Zeit (siehe [Störungen](faults.de.md#zeitverhalten-und-zuverlässigkeit)).

Die Integration speichert nur die normalisierte aktive Ausgangsliste, die
nötig ist, um doppelte Ereignisse nach einem Neustart von Home Assistant zu
vermeiden. Keine rohe Cloud-Antwort wird gespeichert. Mit
`home_assistant_observed` gekennzeichnete Zeitstempel sind
Beobachtungszeiten und dürfen nicht mit der genauen Start- oder Endzeit
verwechselt werden, die das Gerät anzeigt.

## Urlaubszeiten

<a id="holiday-periods"></a>

Die Urlaubsunterstützung ist optional und wird nur angelegt, wenn das Gateway
mindestens eine der dokumentierten PointT-Ressourcen liefert. Sie ist bewusst
von `/system/awayMode/enabled` getrennt.

| Entität | HA-Typ | PointT-Ressource | PointT meldet beschreibbar | In HA steuerbar | Abfrage |
|---|---|---|:---:|:---:|---:|
| Urlaubsmodus aktiv | Binärsensor | `/holidayMode/activeModes`, mit Rückfall auf geprüfte Zeiträume | Keine Annahme | Nein | 5 min; 10 min mit cloudschonendem Profil |
| Urlaubsmodus aktiv (je Heiz- und Warmwasserkreis) | Binärsensor | `/heatingCircuits/{hc}/holidayMode/activated`, `/dhwCircuits/{dhw}/holidayMode/activated`, `/holidayMode/activeModes`, Urlaubszeiten und ihre Kreise | Keine Annahme | Nein | 5 min; 10 min mit cloudschonendem Profil |
| Urlaub aktiv (laut Gerät) (je Heiz- und Warmwasserkreis, deaktiviert) | Diagnose-Binärsensor; an bei `hmN` oder `on`, aus bei leer oder `off`, sonst unbekannt; *Urlaubsmodus aktiv* bleibt die Hauptanzeige | `/heatingCircuits/{hc}/holidayMode/activated`, `/dhwCircuits/{dhw}/holidayMode/activated` | Nein | Nein | wie von der Cloud angeboten; mit lokalem iCom-Zugang 15 min |
| Im Urlaub aus (berechnet) (je Heiz- und Warmwasserkreis, der seinen Urlaub meldet, deaktiviert) | Diagnose-Binärsensor; an, wenn der Kreis einem Urlaubsplatz folgt, dessen Betriebsart für ihn (`hcMode` oder `dhwMode`) `off` ist, aus außerhalb eines Urlaubs oder bei einer anderen Betriebsart, sonst unbekannt; ein Heizkreis hat das Attribut `cooling_off` (Kühlen ist im Urlaub immer aus) | `/heatingCircuits/{hc}/holidayMode/activated`, `/dhwCircuits/{dhw}/holidayMode/activated`, `/system/holidayModes/hmN/hcMode`, `/system/holidayModes/hmN/dhwMode` | Nein | Nein | wie die Werte, aus denen er berechnet wird |
| Nächster Urlaub | Zeitstempelsensor | `/holidayMode/list`, `/holidayMode/configuration` | Keine Annahme | Nein | 5 min; 10 min mit cloudschonendem Profil |
| Urlaubszeiten | Kalender | `/holidayMode/list`, `/holidayMode/configuration`; Schreiben über `/holidayMode[/<id>]` | Abhängig von den Fähigkeiten | Anlegen, Bearbeiten, Löschen, wenn sicher angeboten | 5 min; 10 min mit cloudschonendem Profil; sofortiges Rücklesen nach dem Schreiben |

Der Kalender unterstützt mehrere Zeiträume. PointT-Zeitstempel behalten ihren
Versatz; Zeitstempel ohne Zeitzone verwenden die Zeitzone des Gateways, wo
vorhanden, sonst die Zeitzone von Home Assistant. Ungültige oder
unvollständige Zeiträume werden einzeln übergangen, ein fehlerhafter Eintrag
kann die gültigen also nicht verdecken. Enddaten ohne Uhrzeit gelten
einschließlich.
**Urlaubsmodus aktiv** zählt Einträge der Form `hmN` in
`/holidayMode/activeModes` (Urlaub N) als aktiv, ebenso einen eindeutigen
Ein-Wert: `on`, `active`, `enabled`, `running`, `true` oder `1`
(Groß-/Kleinschreibung, Leerzeichen, Bindestriche und Unterstriche zählen
nicht), den Wert true und eine Zahl ungleich 0. Ein leerer Eintrag, ein
bekannter Aus-Wert (zum Beispiel `off`, `inactive` oder `false`), der Wert
false oder 0 bedeutet, dass kein Urlaub aktiv ist. Jeder andere Eintrag allein
macht den Zustand unbekannt statt an; dann entscheiden die gerade laufenden
Urlaubszeiten.

Jeder Heiz- und Warmwasserkreis, für den ein Urlaub gelten kann (iCom: Kreise
mit eigenem Urlaubszustand oder von einem Platz angeboten; K30/K40: die
Kreise, die die Urlaubskonfiguration anbietet; nie Lüftung), bekommt an seinem
Kreis einen eigenen Binärsensor **Urlaubsmodus aktiv**, standardmäßig
aktiviert. Sein Zustand folgt dem eigenen Urlaubszustand des Kreises, wo das
Gateway einen meldet (`hmN` an, leer oder `off` aus, alles andere
unbekannt), dann den aktiven Urlauben, die `activeModes` nennt, und den
ihnen zugeordneten Kreisen, dann einem gerade laufenden, dem Kreis
zugeordneten Urlaub. Eine vollständige Liste ohne einen solchen Urlaub
bedeutet aus; sonst ist der Zustand unbekannt. Seine Attribute `start` und
`end` nennen den Urlaub, der gilt. Die Kreise von K30/K40-Urlauben werden
aus ihren Zuordnungen übernommen. Mit einem HMI800 HP Light bekommen nur
Heizkreise einen Sensor, und jeder laufende Urlaub gilt für sie (erwartet,
ungetestet).

Der Sensor **Nächster Urlaub** zeigt auf der Geräteseite den Beginn des
aktuellen oder nächsten Zeitraums. Seine Attribute enthalten das Ende, ob der
Zeitraum gerade aktiv ist und ob es ein ganztägiger Zeitraum ist.

Aktionen zum Anlegen, Bearbeiten und Löschen erscheinen nur, wenn die Listen-
und Konfigurationsressourcen aktuell sind und das Schema vollständig
verstanden ist. Bearbeiten im Kalender erhält alle PointT-Verhaltensfelder und
ändert nur die Daten und den unterstützten Cloud-Namen. Neue Zeiträume
verwenden die Standardvorgaben für betroffene Kreise und das Urlaubsverhalten.
Wiederholungen, Beschreibungen und Orte werden nicht unterstützt.

Der Dialog **Konfigurieren** der Integration bearbeitet die PointT-eigenen
Felder, die der Standardkalender von Home Assistant nicht anzeigen kann:
Kreiszuordnungen, Heizbetriebsart, Warmwasserbetriebsart, Lüftungsbetriebsart,
thermische Desinfektion und die konstante Temperatur. Felder und
Auswahlmöglichkeiten werden dynamisch aus `/holidayMode/configuration`
abgeleitet; nicht unterstützte Auswahlmöglichkeiten entfallen. Jede Änderung
wird einmal gesendet und erfordert ein bestätigtes Rücklesen der Liste. Die
Diagnosedaten von Home Assistant enthalten nur die Ressourcenunterstützung,
die Schreibverfügbarkeit und Parserzähler, keine Urlaubsdaten, Namen oder
rohen Konfigurationsdaten.

## Gateway und Anlage

<a id="gateway-and-system"></a>

| Entität | HA-Typ | PointT-Ressource / Teilwert | PointT meldet beschreibbar | In HA steuerbar | Abfrage |
|---|---|---|:---:|:---:|---:|
| Marke | Diagnosesensor | `/gateway/brand` | Nein | Nein | nur beim Start |
| Seriennummer (deaktiviert) | Diagnosesensor | `/gateway/serialId` | Nein | Nein | nur beim Start |
| Gateway-ID (deaktiviert; der Wert ist die Gateway-Nummer) | Diagnosesensor | `/gateway/uuid` | Nein | Nein | nur beim Start |
| Datum und Uhrzeit | Diagnosesensor | `/gateway/dateTime` | Nein | Nur mit der Aktion **Gateway-Uhr stellen**, wo das Gateway die Uhr als beschreibbar meldet (erwartet, ungetestet; siehe [Heizungsbedienung](heating-controls.md#gateway-werte-update-und-uhr)) | 15 min |
| Softwarefamilie | Diagnosesensor | `/gateway/swPrefix` | Nein | Nein | nur beim Start |
| Datenverarbeitungsstatus (deaktiviert) | Diagnosesensor | `/gateway/dataProcessing/status` | Nein | Nein | nur beim Start |
| Zeitzone | Diagnosesensor | `/gateway/tzInfo/timeZone` | Ja | Nein | 5 min |
| Zeitzone (Auswahl; deaktiviert; nur wo das Gateway die Zeitzone als beschreibbar meldet; der Wert daneben heißt dann *Zeitzone (Status)*): die Werte, die das Gateway auflistet, sonst die Zeitzonennamen, die Home Assistant kennt. Eine Auswahl schreibt den Namen einmal und liest ihn zurück; Urlaube und Zeitprogramme lesen ihre Zeiten dann in der neuen Zone. Erwartet, ungetestet | Auswahl, Konfiguration | `/gateway/tzInfo/timeZone` | Ja | Ja | 5 min |
| Automatische Updates, Letzte Update-Prüfung, Letztes Update (deaktiviert) | Diagnosesensoren | `/gateway/update/enabled`, `lastCheck`, `lastUpdate` | Nein | Nein | 15 min |
| Automatische Gateway-Updates (Schalter; deaktiviert; nur wo die Firmware-Update-Liste die Einstellung als änderbar meldet; siehe [Firmware-Update](#firmware-update)) | Schalter, Konfiguration | die Firmware-Update-Liste der Cloud, kein Ressourcenpfad | — | Ja | mit der Firmware-Update-Liste |
| Gateway-Update starten (Taste; deaktiviert; nur verfügbar, solange ein Update angeboten wird; siehe [Firmware-Update](#firmware-update)) | Taste, Konfiguration | `/gateway/update/triggerRequest` | — | Ja | — |
| LED-Abschaltzeit (deaktiviert; nur bei Gateways, die sie melden). Wo das Gateway sie als beschreibbar meldet, auch eine Zahl (*Konfiguration*, deaktiviert) in den gemeldeten Grenzen und Schritten, ohne Grenzen 0 bis 180; die Einheit nur wie gemeldet. Erwartet, ungetestet | Diagnosesensor; Zahl | `/gateway/leds/inactivityTimeout` | Wo gemeldet | Wo beschreibbar | 1 h |
| WLAN-Signalstärke (deaktiviert; in dB oder dBm wie gemeldet) | Diagnosesensor | `/gateway/wifi/rssi` | Nein | Nein | 15 min |
| WLAN-IPv4-Adresse, WLAN-IPv6-Adresse, WLAN-MAC-Adresse (deaktiviert) | Diagnosesensoren | `/gateway/wifi/ip/ipv4`, `/gateway/wifi/ip/ipv6`, `/gateway/wifi/mac` | Nein | Nein | nur beim Start |
| Nutzungsbedingungen akzeptiert (deaktiviert; nur angezeigt, nie geschrieben) | Diagnosesensor | `/gateway/tosAccepted` | Ja | Nein | nur beim Start |
| Systemzeit (deaktiviert; nur angezeigt, nie geschrieben) | Diagnosesensor | `/system/dateTime` | Ja | Nein | 15 min |
| Abgeschlossene Einrichtungsschritte (deaktiviert; die Schritte als ein Text, durch Kommas getrennt; nur angezeigt, nie geschrieben) | Diagnosesensor | `/gateway/wizardStepsDone` | Ja | Nein | 15 min |
| Uhrabweichung des Gateways (berechnet; deaktiviert) | Diagnosesensor, Sekunden | `/gateway/DateTime` gegen die Uhrzeit von Home Assistant | Nein | Nein | 15 min |
| Gateway-Teilenummer (deaktiviert; nicht ohne Cloud-Konto) | Diagnosesensor, Text | die Teilenummer, die die Cloud für das Gateway führt (`GET gateways/{id}/partnumber`); der letzte Wert bleibt über einen Neustart (erwartet, ungetestet) | Nein | Nein | einmal je Start, solange aktiviert; nach einer fehlgeschlagenen Antwort nicht mehr |
| Land der Wärmepumpe (iCom-Gateway mit Wärmepumpe; deaktiviert) | Diagnosesensor, Text | die Busanfrage `/system/busReq?emsData=0804840401` des Gateways, über die Cloud; ein kurzer Text oder eine ganze Zahl, sonst nichts; nie in der Diagnose (erwartet, ungetestet) | Nein | Nein | beim Aktivieren, dann einmal am Tag; nicht während einer Cloud-Pause |
| Softwareupdate – Aktueller Update-Fortschritt | Diagnosesensor | `/gateway/update/status` → `progress.cur_percent` | Nein | Nein | 15 min |
| Softwareupdate – Aktueller Update-Schritt | Diagnosesensor | `/gateway/update/status` → `progress.cur_step` | Nein | Nein | 15 min |
| Softwareupdate – Update-Schritte gesamt | Diagnosesensor | `/gateway/update/status` → `progress.nsteps` | Nein | Nein | 15 min |
| Softwareupdate – Update-Fortschritt | Diagnosesensor | `/gateway/update/status` → `progress.percent` | Nein | Nein | 15 min |
| Softwareupdate – Status | Diagnosesensor | `/gateway/update/status` → `status.value` | Nein | Nein | 15 min |
| Anlage: Softwareupdate – Status, Fortschritt, aktueller Schritt und Schritte gesamt (deaktiviert; wo die Cloud sie beantwortet) | Diagnosesensoren | `/system/update/status` → `status.value`, `progress.*` | Nein | Nein | 15 min |
| Anlage: Softwareupdate-Bericht (deaktiviert; wo die Cloud ihn beantwortet): das Ergebnis des letzten Updates (erfolgreich, fehlgeschlagen oder abgebrochen); Attribute `module_count` und `modules` (höchstens 8, jeweils mit Ergebnis, vorheriger Softwareversion, Statuscode, Zeit und Anzahl der Protokolleinträge). Die Gateway-ID, die Modul- und Verteilungs-IDs und die Protokolltexte des Berichts werden nie angezeigt; die Diagnosedaten lassen den Bericht weg, und die gespeicherte Liste erkannter Werte behält nur die angezeigten Felder | Diagnosesensor | `/system/update/report` | Nein | Nein | 1 h |
| Firmwareversion | Diagnosesensor | `/gateway/versionFirmware` | Nein | Nein | nur beim Start |
| Firmware | Update-Entität | Liste der Firmware-Updates (`firmwareUpdates`, kein Ressourcenpfad) | Nein | Nein | 10 min nach dem Start, dann 6 h |
| Hardwareversion | Diagnosesensor | `/gateway/versionHardware` | Nein | Nein | nur beim Start |
| Aktuelle Wärmeanforderung | Sensor | `/heatSources/actualHeatDemand` | Nein | Nein | 60 s |
| Aktuelle Modulation (bei manchen Kesseln über 100 %; bei einer Wärmepumpe nennt die App sie *Compressor power*) | Sensor | `/heatSources/actualModulation` | Nein | Nein | 60 s |
| Heizbetrieb | Diagnosesensor | `/heatSources/chStatus` | Nein | Nein | 60 s |
| Status Kompressor (mit einem lokalen Zugang auch aus dem Status des Kältekreises, siehe [Beobachtungspaare](observation-pairs.md#verified-pair-catalog)) | Sensor | `/heatSources/compressor/status` | Nein | Nein | 60 s |
| Elektrische Leistung Kompressor (nur wo die Cloud sie beantwortet; mit einem lokalen Zugang bleibt die bestehende lokale Entität gleichen Namens, und Cloud- und lokaler Wert sind ein [Paar](observation-pairs.md#verified-pair-catalog): **Lokale Werte für vorhandene Entitäten** entscheidet, welchen sie zeigt) | Sensor, W | `/heatSources/compressor/powerElecActual` | Nein | Nein | 60 s |
| Leistung Zuheizer (nur wo die Cloud sie beantwortet; mit einem lokalen Zugang wie oben; vom Regler berechnet, nicht gemessen, siehe [Zuheizerwerte sind berechnet](#auxiliary-heater-values-are-calculated)) | Sensor, W | `/heatSources/eHeater/powerElecActual` | Nein | Nein | 60 s |
| Modulation Zuheizer (nur wo die Cloud sie in % beantwortet; nicht jede Gateway-Firmware liefert sie, K40-Gateways mit Firmware 16.00.01 schon) | Diagnosesensor, % | `/heatSources/additionalHeater/powerElecActualModulation` | Nein | Nein | 60 s |
| Vorlauftemperatur primär (TC1) (K30/K40 in der Cloud; aktiviert, und einmalig aktiviert bei einer Installation, bei der die Integration ihn als Wert deaktiviert hatte, außer „Neu hinzugefügte Entitäten aktivieren“ ist ausgeschaltet; der Marker 32768 eines kurzgeschlossenen Fühlers zeigt unbekannt; in einer Einheit, die keine Temperatur ist (zum Beispiel %), bleibt er ein unbenannter, deaktivierter Diagnosewert unter derselben Entity-ID; mit einem lokalen Zugang bleibt die bestehende lokale Entität, und der Cloud-Wert ist ihre zweite Quelle mit den zwei deaktivierten Diagnose-Entitäten „(lokal)“ und „(Cloud)“, siehe [Quellenauswahl](source-selection.de.md)) | Sensor, °C | `/heatSources/additionalHeater/flowTemp` | Nein | Nein | 60 s |
| Ersatzbetrieb (wie oben; der Text wie gemeldet) | Diagnosesensor | `/heatSources/fallbackOperation/status` | Nein | Nein | 60 s |
| Hybrid-Regelungsart (deaktiviert; wie oben; der Text wie gemeldet) | Diagnosesensor | `/heatSources/hybrid/controlType` | Nein | Nein | 15 min |
| Temperatur hydraulische Weiche (wie oben; °C) | Diagnosesensor, °C | `/heatSources/hybrid/llhTemperature` | Nein | Nein | 60 s |
| Systemdruck Außeneinheit (wie oben; eine Druckeinheit) | Diagnosesensor, bar | `/heatSources/hybrid/oduSystemPressure` | Nein | Nein | 60 s |
| Modulation Primärpumpe (die Pumpe am Wärmeerzeuger einer iCom-Wärmepumpe; mit einem iCom-Zugang auch lokal gelesen, wo die Cloud ihn verweigert) | Diagnosesensor, % | `/heatSources/CHpumpModulation` | Nein | Nein | 60 s |
| iCom-Werte, die die Cloud verweigert (#157): von einem lokalen iCom-Zugang gelesen, wo die Erkennung der Cloud sie verweigert hat (403, 404) oder nie erreicht hat, für die Entität, die der Cloud-Wert hätte (dieselbe eindeutige ID; eine Cloud, die später antwortet, setzt sie fort); eine Anlage ohne Cloud liest sie mit ihrem Baum. Aktiviert: *Pumpenmodulation* (je Heizkreis, %), *Vorlauftemperatur Wärmeerzeuger* und *Vorlauf-Solltemperatur Wärmeerzeuger* (°C), *Temperatur hydraulische Weiche* (`/system/sensors/temperatures/switch`, °C), *Kreisstatus* (je Heiz- und Warmwasserkreis, der Text wie gemeldet), *Betriebszeit* (je Warmwasserkreis), *Betriebszeit Heizen* und *Betriebszeit Zuheizer* (Minuten in Stunden angezeigt, wachsende Summen), *Wasserdurchfluss* (je Warmwasserkreis, L/min). Erwartet, mit Werten an einer echten Installation ungetestet | Diagnosesensoren | `/heatingCircuits/<hc>/{pumpModulation,status}`, `/heatSources/{applianceSupplyTemperature,supplyTemperatureSetpoint}`, `/system/sensors/temperatures/switch`, `/dhwCircuits/<dhw>/{status,workingTime,waterFlow}`, `/heatSources/workingTime/{centralHeating,secondBurner}` | Nein | Nein | lokal: 2 min (Messwerte), 5 min (Texte, Betriebszeiten); 15 min, solange nur deaktivierte Entitäten ihn zeigen und kein berechneter Wert ihn nutzt |
| Weitere iCom-Werte, die die Cloud verweigert (deaktiviert; wie oben): *Vorlauftemperatur Gerät*, *Modulations-Sollwert* und *Leistungs-Sollwert* (%), *Lüfterdrehzahl-Sollwert* (U/min), *Nennleistung Heizen* und *Nennleistung Warmwasser* (kW), *Schornsteinfeger-Betrieb*, die eigene *Modulation* eines Wärmeerzeugers und *Wärmeerzeuger aktiv*, *Schnellaufheizung* (%) und *Raum-Solltemperatur* (°C) je Heizkreis, *Minimale Außentemperatur* (°C), *Anlagenart* und *Verbrauch Energie-Monitoring* (kWh, ein am Gerät eingestellter Aufzeichnungswert, keine wachsende Summe). Einstellungen darunter werden nur angezeigt, nie geändert. Keine Entität: Zugangsdaten; die Listen `delayTimer` und `hs1/info` selbst (ihre Anzahl an Einträgen: siehe [Wärmeerzeuger](#heat-sources)); die übrigen Einstellungen des Energie-Monitorings siehe unten | Diagnosesensoren | `/system/appliance/actualSupplyTemperature`, `/heatSources/{burnerModulationSetpoint,powerSetpoint,fanSpeed_setpoint,nominalCHPower,nominalDHWPower,ChimneySweeper}`, `/heatSources/<hs>/{actualModulation,flameStatus}`, `/heatingCircuits/<hc>/{fastHeatupFactor,temperatureRoomSetpoint}`, `/system/{minOutdoorTemp,systemType}`, `/heatSources/energyMonitoring/consumption` | Nein | Nein | lokal: 15 min; aktiviert 2 min (Messwerte), 5 min (Texte, Einstellungen, der Verbrauch) |
| Benannte iCom-Werte (#166; vor 0.9.4 deaktivierte Werte ohne Namen wie *Supply Temperature Setpoint*; die Entity-IDs bleiben). Aktiviert: *Vorlauf-Solltemperatur* je Heizkreis (°C; die Zustände `off_heat` und `off_cool` eines ausgeschalteten Kreises zeigen unbekannt mit `reported_state: off`), *Warmwassertemperatur 2* (°C, der zweite Warmwasserfühler eines Kessels), *Aktuelle Leistung Wärmeerzeuger* (kW, die Summe; bei einem einzigen Wärmeerzeuger gleich seiner eigenen *Aktuelle Leistung*), *Aktuelle Leistung Heizen* und *Aktuelle Leistung Warmwasser* (kW) und *Abgastemperatur Wärmeerzeuger* (°C, neben dem Abgaswert der Anlage; `open` und `short` seiner Zustandsliste zeigen unbekannt). Eine Installation, bei der die Integration einen dieser Werte deaktiviert hatte, bekommt ihn mit dem Update auf 0.9.4 einmalig aktiviert, außer „Neu hinzugefügte Entitäten aktivieren“ ist ausgeschaltet; einer, den du deaktiviert hast, bleibt es. Deaktiviert, mit unklarer Bedeutung und nach dem Pfad benannt, nur in ihrer Einheit angezeigt: *Brennerleistung Sollwert* (kW), *Gas-Luft-Druck* (Pa, auch unter 0), *Energie-Monitoring Tankstand*, *Energie-Monitoring minimaler Tankstand* und *Energie-Monitoring maximaler Tankstand* (kWh, keine wachsende Summe), *Energie-Monitoring Korrekturfaktor* (ohne Einheit) und *Energie-Monitoring Startzeit* (der Text wie gemeldet); wo das Gerät sie als schreibbar mit beiden Grenzen meldet, sind die Tankwerte, der Verbrauch und der Korrekturfaktor auch Zahlen (*Konfiguration*, deaktiviert; siehe [Heizungsbedienung](heating-controls.md#brennstofftank-und-energie-monitoring)). Einstellungen darunter werden nur angezeigt, nie geändert. Angezeigt, wo die Cloud sie anbietet; mit einem lokalen iCom-Zugang auch lokal gelesen, wo die Cloud sie verweigert (wie oben), und eine Anlage ohne Cloud liest sie mit ihrem Baum. Erwartet, mit Werten an einer echten Installation ungetestet | Diagnosesensoren | `/heatingCircuits/<hc>/supplyTemperatureSetpoint`, `/heatSources/{actualPower,actualCHPower,actualDHWPower,chimneyTemperature,burnerPowerSetpoint,gasAirPressure}`, `/heatSources/energyMonitoring/{tankLevel,minTankLevel,maxTankLevel,correctionFactor,startDateTime}`, `/system/sensors/temperatures/hotWater_t2` | Nein | Nein | 60 s, wie die Vorlauftemperatur eines Kreises (die Werte des Energie-Monitorings: 15 min); lokal: 2 min (aktiviert; die Werte des Energie-Monitorings 5 min), 15 min (deaktiviert) |
| Systemfühler einer iCom-Anlage, benannt wie in der App: *Abgastemperatur (Systemfühler)* und *Rücklauftemperatur (Systemfühler)* (unterschieden von Abgas- und Rücklauftemperatur des Wärmeerzeugers), *Vorlauftemperatur T1* und *Vorlauf-Sollwert T1*. Eine bestehende Installation behält ihre Entity-IDs | Sensoren | `/system/sensors/temperatures/{chimney,return,supply_t1,supply_t1_setpoint}` | Nein | Nein | 60 s |
| Fachmannzugang, Fachmann-Schreibzugriff, Protokollierung freigegeben (iCom-Gateway, lokaler Zugang) | Diagnosesensoren, an oder aus (auch in Großbuchstaben oder als true/false gemeldet), jeder andere Wert wie gemeldet; nur angezeigt, `/gateway` wird nie geschrieben; Freigaben für Fachbetriebe bleiben in der App | `/gateway/instAccess`, `/gateway/instWriteAccess`, `/gateway/logging/userAcceptance` | Nein | Nein | lokal: 15 min |
| Zustände der Leistungsbeschränkung (nur wo die Cloud sie beantwortet): die Bereiche, die eine Leistungsbegrenzung betrifft, und jeder andere Zustand einer Leistungsbeschränkung, mit den Namen, Zuständen und Voreinstellungen derselben [lokalen Werte](#readings-only-the-local-access-provides) (Silent-Modus und EVU-Sperre aktiviert, alle anderen deaktiviert; die Bedeutung der Zustände ist erwartet, an einer echten Installation ungetestet); mit einem lokalen Zugang bleibt die bestehende lokale Entität, und der Cloud-Wert ist ihre zweite Quelle | Sensor, Zustand | `/system/powerConstraints/affectedDomain/…`, `/system/powerConstraints/…/status` | Nein | Nein | 60 s (`…/status`), 15 min (Bereiche) |
| Status elektrischer Zuheizer | Sensor | `/heatSources/Source/eHeater/status` | Nein | Nein | 60 s |
| Status des primären Zuheizers (nur wo die Cloud ihn beantwortet; K30/K40-Gateways tun das nicht, dort gibt es keine Entität) | Sensor | `/heatSources/additionalHeater/primary/status` | Nein | Nein | 60 s |
| Betriebsart des Zuheizers | Diagnosesensor (deaktiviert) und Auswahl | `/heatSources/additionalHeater/operationMode` | Ja | Ja | 5 min; gestaffeltes Rücklesen nach einer Änderung |
| Typ des primären Zuheizers (deaktiviert) | Diagnosesensor | `/heatSources/additionalHeater/primary/type` | Nein | Nein | nur beim Start |
| Notbetrieb | Sensor | `/heatSources/currentEmergencyMode` | Nein | Nein | 60 s |
| Vorlauftemperatur Anlage, mit einer Wärmepumpe *Vorlauftemperatur Anlage (T0)* | Sensor | `/heatSources/actualSupplyTemperature` | Nein | Nein | 60 s |
| Energiemanagement-Status | Sensor | `/heatSources/emStatus` | Nein | Nein | 60 s |
| Wärmeerzeuger aktiv (gibt es auch bei Kesseln) | Sensor; bei einer Wärmepumpe deaktiviert angelegt (siehe [Standardaktivierung](#maturity-and-default-activation)) | `/heatSources/flameStatus` | Nein | Nein | 60 s |
| Rücklauf zum Wärmeerzeuger | Sensor | `/heatSources/returnTemperature` | Nein | Nein | 60 s |
| Frostschutztemperatur Kühlung (laut App eine Mindesttemperatur gegen Frost an Bauteilen der Wärmepumpe; ob Mess- oder Sollwert, ist nicht belegt) | Sensor | `/heatSources/passiveCooling/inflowTemp` | Nein | Nein | 60 s |
| PV-Kontaktstatus | Sensor | `/heatSources/pvContactState` | Nein | Nein | 60 s |
| Smart Function aktiv | Sensor oder Binärsensor | `/heatSources/smartFunction/active` | Nein | Nein | 60 s |
| Smart Function aktiviert (deaktiviert); Schalter **Automatische Abwesenheit** (Konfiguration; standardmäßig aktiviert) | Diagnosesensor oder Binärsensor und Schalter | `/heatSources/smartFunction/enabled` | Abhängig von den Fähigkeiten | Ja, nur als Text `on`/`off` mit Schreibberechtigung (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Standby-Betrieb | Sensor | `/heatSources/standbyMode` | Nein | Nein | 60 s |
| Systemdruck | Sensor | `/heatSources/systemPressure` | Nein | Nein | 60 s |
| Systemdruckstatus (berechnet; die drei unteren Grenzen genügen, die drei oberen zählen nur zusammen; die untere Normalgrenze selbst ist niedrig; kein Status, solange Druck und Grenzen verschiedene Einheiten melden) | Abgeleiteter Statussensor | Systemdruck und `/heatSources/systemPressureRange` | Nein | Nein | mit dem Systemdruck |
| Leistungsbegrenzung gesamt (berechnet) (deaktiviert; an einem Gateway, das einen seiner Werte meldet) | Binärsensor; an, solange die Leistungsbegrenzung oder der Leistungswächter an ist oder eine Leistungsbeschränkung einen Zuheizer oder den Kältekreis begrenzt; an einer Hybridanlage nur die Leistungsbegrenzung (siehe [berechnete Werte](calculated-values.de.md#leistungsbegrenzung-und-warmwasser-zustand)) | `/system/powerLimitation/active`, `/system/powerGuard/active`, `/system/powerConstraints/affectedDomain/…` | Nein | Nein | wie die Werte, aus denen er berechnet wird |
| Warmwasser-Zustand (berechnet) (deaktiviert; an einer Wärmepumpenanlage mit Warmwasserkreisen) | Diagnosesensor, Zustand: `heating_up`, `on`, `off`, `unknown` (siehe [berechnete Werte](calculated-values.de.md#leistungsbegrenzung-und-warmwasser-zustand)) | `/heatSources/compressor/status`, `/heatSources/Source/eHeater/status`, `/dhwCircuits/{dhw}/charge`, `…/currentTemperatureLevel`, `…/currentSetpoint` | Nein | Nein | wie die Werte, aus denen er berechnet wird |
| Zulässiger Druckbereich – Hoher Systemdruck | Diagnosesensor | `/heatSources/systemPressureRange` → `highSystemPressure` | Nein | Nein | nur beim Start |
| Zulässiger Druckbereich – Absoluter Maximaldruck | Diagnosesensor | `/heatSources/systemPressureRange` → `absoluteHighPressure` | Nein | Nein | nur beim Start |
| Zulässiger Druckbereich – Niedriger Systemdruck | Diagnosesensor | `/heatSources/systemPressureRange` → `lowSystemPressure` | Nein | Nein | nur beim Start |
| Zulässiger Druckbereich – Abschaltdruck | Diagnosesensor | `/heatSources/systemPressureRange` → `shutOfPressureThreshold` | Nein | Nein | nur beim Start |
| Zulässiger Druckbereich – Obere Druckgrenze | Diagnosesensor | `/heatSources/systemPressureRange` → `highPressureThreshold` | Nein | Nein | nur beim Start |
| Zulässiger Druckbereich – Untere Druckgrenze | Diagnosesensor | `/heatSources/systemPressureRange` → `lowPressureThreshold` | Nein | Nein | nur beim Start |
| Abwesenheitsmodus | Sensor und Schalter | `/system/awayMode/enabled` | Ja | Ja | 5 min; Rücklesen nach einer Änderung |
| Marke | Diagnosesensor | `/system/brand` | Nein | Nein | nur beim Start |
| Land (deaktiviert) | Diagnosesensor | `/system/country` | Nein | Nein | nur beim Start |
| Systeminformationen (deaktiviert) | Text-Diagnosesensor mit Modulnamen, Versionen und bereinigten Attributen | `/system/info` | Nein | Nein | nur beim Start |
| Wärmeerzeuger | Diagnosesensor, aktiviert (siehe [Modelle der Wärmeerzeuger](#heat-generator-models)) | Modulliste von `/system/info` (Cloud) oder `/system/basicInfo` (lokaler Zugang) | Nein | Nein | mit diesen Abrufen, keine eigene Anfrage |
| Systembus | Diagnosesensor | `/system/bus` | Nein | Nein | 15 min |
| Saisonumschaltung | Auswahl | `/system/seasonOptimizer/mode` | Abhängig von den Fähigkeiten | Ja, mit angebotenen Optionen und Schreibberechtigung | 5 min; Rücklesen nach einer Änderung |
| Heizgrenze Außentemperatur (zentral, Zahl) | Zahlen-Bedienelement (standardmäßig aktiviert), nur mit Grenzen | `/system/seasonOptimizer/heatingThreshold` | Ja, wo gemeldet | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Kühlbeginn Außentemperatur (zentral, Zahl) | Zahlen-Bedienelement (standardmäßig aktiviert), nur wenn der Pfad gefunden wird | `/system/seasonOptimizer/coolingThreshold` | Ja, wo gemeldet | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Aktueller Heiz-/Kühlstatus (deaktiviert) | Diagnosesensor | `/system/globalSeasonOptimizer/currentMode` | Nein | Nein | 60 s |
| iSRC-Unterstützung (deaktiviert) | Diagnosesensor | `/system/iSRC/supportStatus` | Nein | Nein | nur beim Start |
| Quelle der Außentemperatur | Diagnosesensor | `/system/sensors/temperatures/outdoorTemperatureSource` | Nein | Nein | 15 min |
| Außentemperatur | Sensor | `/system/sensors/temperatures/outdoor_t1` | Nein | Nein | 15 min |
| Wartungsanforderung, Erste Wartungsanforderung, Verriegelnde Störung (aktiviert; ein Raumregler zeigt stattdessen seine eigenen Wartungsentitäten) | Diagnosesensor; Wartungsanforderung und verriegelnde Störung an oder aus, die erste Wartungsanforderung wie gemeldet | `/system/appliance/maintenanceRequest`, `/system/appliance/firstMaintenanceRequest`, `/system/appliance/lockingError` | Nein | Nein | 15 min |
| Anlagentyp | Diagnosesensor; Zustände `heatpump_single`, `heatpump_cascade`, `boiler_single`, `hybrid` (auch für `hybman` und `hybridBoiler`) und `ehybrid` für `eHybrid`, eine Wärmepumpe mit Zuheizer | `/system/type` | Nein | Nein | nur beim Start |
| Variabler Tarif – Unterstützung | Diagnosesensor; Zustände `vta_gateway`, `blocked`, `in_evaluation`, `not_supported`, Attribute `offered` und `entries` | `/system/variableTariff/supportStatus` | Nein | Nein | nur beim Start |
| Tarifoptimierung aktiv (iCom) | Diagnose-Binärsensor | `/application/tbso/enable` | Ja | Nein | 1 h |
| SmartGrid: optimierte Stunde (iCom-Wärmepumpe, deaktiviert) | Diagnose-Binärsensor, Attribut `optimised_hours` | Tarifdienst `/gservice_tariff/relativePrice/{tariff}` | Ja | Nein | einmal am Tag; nach einem Fehler 1 h |
| Tarifnummer (Tarifoptimierung) (iCom) | Diagnosesensor, Attribut `tariff_selected` (false bei 0, 5 oder einer Nummer außerhalb der Grenzen); eine Tarifnummer, keine Kennung | `/application/tbso/electricity/tariffID` | Ja | Nein | 1 h |
| SmartGrid-Tarifoptimierung (iCom, deaktiviert) | Konfigurationsschalter; ein nur mit gewähltem Tarif und jedem Heizkreis auf `manual` | `/application/tbso/enable` | Ja | Ja | 1 h; Rücklesen nach einer Änderung |
| SmartGrid: Preis der aktuellen Stunde (iCom-Wärmepumpe, deaktiviert) | Diagnosesensor, Attribut `hourly_prices` (nicht aufgezeichnet) | Tarifdienst `relativePrice/{tariff}?recording-type=actual` | Ja | Nein | einmal am Tag, solange aktiviert; nach einem Fehler 1 h |

**Schalter und Bereichsaktionen:** Home Assistant nimmt jede Entität ohne
Kategorie mit, wenn du eine Aktion auf einen Bereich, eine Etage oder ein
Gerät aufrufst (zum Beispiel eine Szene „alles aus“). Damit solche Aufrufe
nicht den Abwesenheits- oder Urlaubsmodus starten, sind die Schalter
**Abwesenheitsmodus**, der Warmwasser-**Urlaubsmodus**
(`/system/holidayMode`), der **Urlaubsmodus** des Wasserenthärters und
**Temperaturabsenkung bei Störung** Konfigurationsentitäten. Ihre
eindeutige ID, Entity-ID, ihr Name und ihr Aktivierungszustand ändern sich
nicht; eine bestehende Entität übernimmt die Kategorie, wenn die Integration
lädt. **Extra-Warmwasser** und **Pool** bleiben, wie sie waren, eine
Bereichsaktion kann also weiterhin eine Zusatzladung oder die Poolheizung
starten; eine Szene sollte die gemeinten Entitäten aufführen oder diese beiden
ausnehmen.

**Automatische Abwesenheit (Smart Function):** Auf einer
ConnectKey-Anlage, die `/heatSources/smartFunction/enabled` als
beschreibbaren Text mit genau `on` und `off` meldet (oder ohne Liste mit
dem aktuellen Wert `on` oder `off`), schaltet der Schalter **Automatische
Abwesenheit** sie ein oder aus. Er ist eine Konfigurationsentität,
standardmäßig aktiviert; eine Änderung liest den Wert zuerst,
wird einmal gesendet und zurückgelesen. Ein boolescher Wert oder eine andere
Form behält nur den Lesesensor, der bleibt, wie er war. *Erwartet, an einer
echten Installation ungetestet.*

Der Systemdrucksensor erhält außerdem die sechs geprüften Grenzen als
Zahlenattribute, mit der Einheit im jeweiligen Attributnamen:
`technical_minimum_bar`, `shutdown_pressure_bar`, `normal_minimum_bar`,
`normal_maximum_bar`, `upper_pressure_limit_bar` und
`absolute_maximum_bar`. Der abgeleitete Zustand ist `critical_low`, `low`,
`normal`, `high` oder `critical_high`; Home Assistant zeigt übersetzte
Zustände. Attribute und Status werden nur angelegt, wenn alle sechs Werte
Zahlen sind, endlich, nicht negativ und plausibel geordnet. Anlagen ohne
vollständige Angaben zum Druckbereich erhalten daher keine erfundenen Grenzen.

Der iSRC-Installationsstatus, der iSRC-Unterstützungsstatus und die als nur
lesbarer Sensor angezeigte Saisonumschaltung zeigen übersetzte Zustände.
Geräteschreibweisen wie `TIMEOUT`, `SUPPORTED` oder `forcedHeat` werden zu
den Zuständen `timeout`, `supported` und `forced_heat`; ein unbekannter
Wert bleibt wie gemeldet. Nach einem Update von 0.8.x sind die Zustandswerte
dieser Entitäten daher anders: Automationen und Vorlagen, die die Rohwerte prüfen,
brauchen die neuen.

Drei weitere Werte zeigen übersetzte Zustände: der aktive
Wärmeerzeuger einer Hybridanlage (`/heatSources/hybrid/activeHeatSource`:
Wärmepumpe, Kessel, beide, keiner, unbekannt, Zuheizer, Wärmepumpe und
Zuheizer), die Abluftventilatorstufe einer über die Cloud gelesenen
Lüftungszone (dieselben Zustände wie die lokale Lüfterstufe: aus, Lüfterstufe
1 bis 4, Bedarf) und der leise Betrieb (`/system/lowNoise/mode`, als Sensor
und in seiner Auswahl: inaktiv, aktiv (aus), aktiv (reduziert)). Die Auswahl
sendet weiterhin genau den Code, den das Gateway meldet. Zwei Werte des
aktiven Wärmeerzeugers ändern ihren Zustand: `additionalHeater_only` wird zu
`additional_heater_only` und `heatpump_and_additionalHeater` wird zu
`heatpump_and_additional_heater`; Automationen, die diese beiden Rohwerte
prüfen, brauchen die neuen. Die übrigen Zustände bleiben wie gemeldet, und
ein Wert ohne Übersetzung wird wie gemeldet angezeigt.

Die *Vorlauftemperatur Anlage* (`/heatSources/actualSupplyTemperature`,
„system supply flow temperature“ in der API-Dokumentation) ist die
Vorlauftemperatur der Heizungsanlage, nicht unbedingt der eigene Vorlauf der
Wärmepumpe. Bei einer Wärmepumpe mit Pufferspeicher ist sie der Vorlauf der
Heizungsseite hinter dem Puffer: Während einer Warmwasserladung blieb sie bei
etwa 21 °C, während der Vorlauf der Wärmepumpe (TC1, *Vorlauftemperatur
primär (TC1)*) bei etwa 52 °C lag, und im Heizbetrieb liegt sie einige
Zehntel Kelvin unter TC1. Das Info-Menü des Reglers zeigt sie als
*Vorlauftemperatur*. Die Entität heißt *System supply temperature*
(*Vorlauftemperatur Anlage*); in einer Anlage mit Wärmepumpe kommt ihr
Fühlercode *(T0)* hinzu. Die Vorlauftemperatur eines Heizkreises
(`/heatingCircuits/{hc}/actualSupplyTemperature`) behält ihren Namen.

Manche K30/K40-Gateways melden die Vorlauftemperatur eines Heizkreises als
`/heatingCircuits/{hc}/actualSupplyTemp` und beantworten das übliche
`actualSupplyTemperature` mit „nicht gefunden“. Beide Namen ergeben
denselben Sensor *Vorlauftemperatur* des Kreises, mit der
eindeutigen ID des üblichen Namens; ein Kreis, der beide meldet, zeigt den
üblichen, nie zwei Sensoren. Der kurze Name wird nur gelesen, wo der Kreis ihn
aufführt. Frühere Versionen zeigten den kurzen Namen als eigenen deaktivierten
Diagnosesensor. Hast du ihn eingeschaltet, benannt oder anders geändert, wird
er beim ersten Start zum Sensor *Vorlauftemperatur* des Kreises: Seine
Entity-ID, deine Einstellungen und sein Verlauf bleiben. Ein Eintrag, den die
Integration noch deaktiviert hält, wird entfernt, und sein Wert läuft im
Sensor *Vorlauftemperatur* des Kreises weiter. Hat der Kreis auch den üblichen
Namen gemeldet und daher schon einen Sensor *Vorlauftemperatur*, bleibt dieser
Sensor: Ein Eintrag des kurzen Namens, den du nur eingeschaltet hast, wird
entfernt, und einer, den du benannt oder anders geändert hast, bleibt ohne
Wert, bis du ihn löschst.

Der Status des Softwareupdates, die Quelle der Außentemperatur, der
iSRC-Installationsstatus und der Unterstützungsstatus des variablen Tarifs
ändern sich selten. Die letzten beiden werden nur beim
Start gelesen und die ersten beiden mit den Langzeitwerten (15 Minuten,
30 Minuten mit dem cloudschonenden Profil). Listen und Container, die nur
neue Geräte, Zonen, Solarkreise oder Lüftungszonen erkennen lassen und keine
Entität ergeben (zum Beispiel `/devices/list` oder `/zones/list`), werden
stündlich gelesen. Bei einem Raumregler wird die Zonenliste alle fünf Minuten
gelesen, weil sie das offene Fenster und den Standby jeder Zone zeigt.

### Modelle der Wärmeerzeuger

<a id="heat-generator-models"></a>

Jedes Gateway mit einer Modulliste hat einen Diagnosesensor
**Wärmeerzeuger** (Übersetzungsschlüssel `heat_generator`). Er teilt Karten
und Automationen mit, welche Wärmeerzeuger das Gateway meldet: Inneneinheit,
Außeneinheit, Kessel, Hybridmanager und weitere Kaskadenstufen. Die
Hydraulikkarte kann daraus zum Beispiel eine passende Zeichnung wählen. Der
Sensor ist standardmäßig aktiviert und gehört zum Anlagengerät.

Der Sensor sendet keine eigene Anfrage. Er liest die Modulliste, die die
Cloud (`/system/info`) und der lokale Zugang (`/system/basicInfo`) ohnehin
lesen, und schreibt seinen Zustand nur, wenn sich ändert, was er zeigt. Er
zeigt den Produktnamen, den Hardwaretyp, die Typnummer und den Platz der
Module (siehe [Anlagenkomponenten](system-components.md)). Versionen stehen
nur in den Diagnosedaten und in der privat gespeicherten Zeile des
Anlagenmodells, nie in den Attributen des Sensors oder im Protokoll;
Seriennummern werden nur verglichen, um einen ihnen gleichen Text
wegzulassen, und vom Anlagenmodell nie angezeigt, gespeichert oder
protokolliert. Zeilen ohne Produktnamen (das Gateway, die Bedieneinheit)
zählen nicht als Wärmeerzeuger; die Komponenten darunter erscheinen in
`components`.

Die eindeutige ID ist `<gateway>:heat_generator`. Sie hängt nicht von der
Position eines Moduls, von der Quelle oder von der Sprache ab, die Entität
bleibt also dieselbe mit nur der Cloud, nur dem lokalen Zugang, mit beiden,
nach einem Wechsel zwischen ihnen und nach einem Gerätetausch. Die
Attributschlüssel unten sind feste englische Schlüssel; ihre Werte werden nie
übersetzt.

| Attribut | Inhalt |
|---|---|
| Zustand | Produktname des Hauptwärmeerzeugers: das erste Modul mit der Rolle `heat_source`, sonst `boiler` (reserviert, siehe unten), sonst das erste Modul der Liste; höchstens 255 Zeichen ohne Steuerzeichen. Ohne ein Modul mit Produktnamen: der Name der Komponente am Platz des Wärmeerzeugers (Platz 8), siehe `state_basis` unten. `unknown` ohne beides |
| `heat_generators` | Ein Eintrag je Modul mit `role`, `product_name`, `hardware_type`, `family`, `construction` und `power_kw`, sortiert nach Rolle und dann nach Produktnamen (höchstens 16 Einträge). Kaskaden und Hybridanlagen ergeben mehrere Einträge. |
| `primary` | `family`, `construction`, `power_kw` und `brand_family` des Hauptwärmeerzeugers sowie `outdoor_power_kw`: das `power_kw` seiner Außeneinheit (bei mehreren Außeneinheiten, zum Beispiel in einer Kaskade, die erste in der Reihenfolge von `heat_generators`), sonst `null`; für einfache Abfragen durch Karten |
| `outdoor_unit` | Produktname der (ersten) Außeneinheit, sonst `null` |
| `source` | `cloud` oder `local`: welcher Zugang die angezeigte Liste geliefert hat |
| `table_version` | Version der Modelltabelle, die die Liste ausgewertet hat |
| `known` | `true`, wenn die Modelltabelle das Produkt jedes Moduls beschreibt |
| `heat_source_type` | `air`, `brine` oder `water` aus Belegwerten, nicht aus der Modulliste (siehe [Berechnete Werte](calculated-values.de.md#art-der-wärmequelle)); `null` ohne Beleg |

Die Rollen sind `heat_source`, `boiler`, `outdoor_unit`, `hybrid_manager`
und `other`. Noch kein Eintrag der Modelltabelle vergibt die Rolle `boiler`,
und die Komponententabelle hat keine solche Rolle: Ein Kesselmodul bekommt die
Rolle, die seine Typnummer an seinem Platz hat, oder `other`, bis ein
Kesselmodul in einer echten Modulliste gesehen oder dokumentiert ist.
`construction` ist `monobloc`, `split` oder `compact`. Produktname und
Hardwaretyp werden immer so gemeldet, wie das Gateway sie sendet. Um einen
Tabelleneintrag zu finden, werden sie Wort für Wort verglichen: Ein
Name wird an jedem Zeichen geteilt, das kein Buchstabe und
keine Ziffer ist, Groß-/Kleinschreibung und Wortreihenfolge spielen keine
Rolle, aber jedes Wort muss vorhanden sein, die Zahl einer Baugröße
eingeschlossen. `Logatherm WLW MB-5 AR` ist daher das dokumentierte
`WLW-5 MB AR`, während `WLW MB-7 AR` eine andere Baugröße ist und `WLW MB
AR` allein zu nichts passt. Ein Produktlinienname wie `Logatherm` oder
`Compress` darf nur dort vor einem Namen stehen, wo die Tabelle es erlaubt.
Rolle, Familie, Bauart, Leistung und Markenfamilie kommen nur aus der
Modelltabelle `heat_generator_models.json` und bleiben ohne passenden Eintrag
`null`; nichts wird aus Teilen eines Namens oder aus der Position eines
Moduls in der Liste abgeleitet. Die Rolle kommt aus dem Hardwaretyp.
Die Monoblock-Außeneinheiten WLW-5/7/10/12 MB AR, die
Außeneinheiten AW 4/5/7 OR-S und AW 10/12 OR-T und die Außeneinheiten der
CS3800i AW und CS8800i AW bekommen die Rolle `outdoor_unit` auch aus ihrem
Produktnamen, weil die Unterlagen des Herstellers sie als Außeneinheiten
bezeichnen; eine solche Einheit wird auch erkannt, wenn sie keinen
Hardwaretyp meldet. Ein Modul, dem die
Modelltabelle keine Rolle gibt, zum Beispiel eines ohne Hardwaretyp, die
Rolle, die die [Komponententabelle](system-components.md) seiner Typnummer an
seinem Platz gibt, nur aus einem Eintrag mit der Grundlage `rule`,
`observed`, `documented` oder `expected` (zum Beispiel `outdoor_unit` für
Typ 65281 an Platz 8); Typnummer und Platz gehören nicht zu dem, was ein
Neustart behält, die gespeicherte Zeile des Anlagenmodells gibt sie zurück.
Jeder Tabelleneintrag nennt seinen Beleg: `observed` (in der Modulliste
einer echten Installation gesehen) oder `documented` (in einem Datenblatt
oder auf einer Produktseite des Herstellers angegeben; der Eintrag behält die
Adresse, und nur die in der Tabelle aufgeführten Herstellerseiten werden
akzeptiert). Die Tabelle enthält:

- beobachtet: Logatherm WLW176i-12 TP70 mit der Monoblock-Außeneinheit
  WLW-10 MB AR, wie zusammen in einer echten Modulliste gesehen, und die
  Hardwaretypen `XCU_THH` (Inneneinheit) und `XCU_SRH` (Außeneinheit), die
  auch die offizielle Dokumentation der lokalen API zeigt;
- dokumentiert: die Inneneinheiten WLW176i-12 E/TP70 und WLW186i-12 E/TP70
  und die Monoblock-Außeneinheiten WLW-5/7/10/12 MB AR mit ihren
  Leistungsklassen, die Inneneinheiten CS5800i AW 12 und CS6800i AW 12 (E, M,
  MB), die Außeneinheiten AW 4/5/7 OR-S und AW 10/12 OR-T sowie die
  Außeneinheiten der CS3800i AW und CS8800i AW.

Familien werden je Produktlinie geführt (`wlw176i`, `wlw186i`, `wlw_mb_ar`,
`cs5800i_aw`, `cs6800i_aw`, `aw_or`, `cs3800i_aw`, `cs8800i_aw`); Linien
verschiedener Marken werden nie gleichgesetzt. Eine Außeneinheit, die mehrere
Innenlinien bedient, hat eine eigene Familie, und die Inneneinheit nennt die
Linie. `construction` wird nur gesetzt, wo eine Herstellerunterlage sie
nennt; für die Inneneinheiten WLW176i und WLW186i kommt sie aus der
Systemdokumentation, die die Monoblock-WLW MB AR als einzige Außeneinheit
dieser Anlagen nennt, nicht aus einer Angabe zur Inneneinheit selbst. Die
Leistungsklasse gehört zur Außeneinheit, nicht zum Namen der Inneneinheit,
und wird nur gesetzt, wo eine Unterlage sie für diese Einheit angibt (zum
Beispiel 10 für WLW-10 MB AR und AW 10 OR-T); sonst bleibt sie `null`.
Andere Baugrößen und Linien bleiben ohne Bedeutung, bis ein Eintrag sie
abdeckt; ein aufgeführter Name in anderer Schreibweise ist derselbe Name. Ein
weiteres Modell braucht einen Tabelleneintrag und einen Test; die Entität,
ihre Schlüssel und die Struktur bleiben, wie sie sind. Module ohne
Tabelleneintrag für ihr Produkt werden in den Diagnosedaten unter
`heat_generator.unmapped_modules` aufgeführt; eine solche Meldung lässt die
Tabelle wachsen.

Beispiel: Eine Installation mit einer Logatherm WLW176i-12 TP70 und einer
WLW-10 MB AR meldet:

```yaml
state: Logatherm WLW176i-12 TP70
heat_generators:
  - role: heat_source
    product_name: Logatherm WLW176i-12 TP70
    hardware_type: XCU_THH
    family: wlw176i
    construction: monobloc
    power_kw: null
  - role: outdoor_unit
    product_name: WLW-10 MB AR
    hardware_type: XCU_SRH
    family: wlw_mb_ar
    construction: monobloc
    power_kw: 10
primary:
  family: wlw176i
  construction: monobloc
  power_kw: null
  brand_family: bosch_group
  outdoor_power_kw: 10
outdoor_unit: WLW-10 MB AR
source: local
table_version: 1
known: true
```

Mit Cloud und lokalem Zugang behält eine Liste, in der beide übereinstimmen,
die Quelle, mit der sie angezeigt wurde, eine Antwort des anderen Zugangs
allein schreibt also keinen neuen Zustand. Weichen sie voneinander ab, bleibt
die zuletzt angezeigte Liste, und die Diagnosedaten melden die Abweichung
(`heat_generator.conflict`). Jedes Gateway folgt denselben Regeln,
iCom-Gateways eingeschlossen; ein Modul, dessen Hardwaretyp keinen
Tabelleneintrag und dessen Typnummer keine Rolle hat, bekommt die Rolle
`other`. Die Entität wird angelegt, sobald ein Modul mit Produktnamen, ein
Beleg für den Wärmequellentyp, eine Komponente am Platz des Wärmeerzeugers
(Platz 8) oder eine bekannte Anlagenart (`heat_pump`, `hybrid`, `boiler`)
vorhanden ist; ohne all das gibt es keine Entität und keine
Protokollmeldung. Raumregler bekommen die Entität nie; ihre Modulliste nennt
keinen Wärmeerzeuger. Ein Start aus dem gespeicherten Bestand, der keine
Modulliste behält, behält den letzten Zustand einer bestehenden Entität; die
gespeicherte Zeile des Anlagenmodells liefert die neuen Attribute sofort, ein
Neustart schreibt also keinen neuen Zustand.

#### Schnittstelle für Karten (Vertrag 1)

<a id="interface-for-cards-contract-1"></a>

Der Sensor gibt die Version seiner Schnittstelle in `contract_version` an
(jetzt `1`). Vertrag 1 behält jeden Schlüssel des früheren Sensors mit
denselben Werten und derselben Bedeutung und fügt nur Schlüssel hinzu. Ein
Sensor ohne `contract_version` ist eine ältere Version und hat die Schlüssel
der Tabelle oben ohne die neuen. Jeder Schlüssel von Vertrag 1 ist immer
vorhanden; Listen können leer und Werte `null` sein. Ein Sensor ohne Modul mit
Produktnamen hat `heat_generators: []`, `known: false`, `source: null`,
`outdoor_unit: null` und jeden Wert von `primary` auf `null`. Das Schema ist
als
[`schemas/heat-generator-sensor.v1.json`](schemas/heat-generator-sensor.v1.json)
veröffentlicht.

- Neue Schlüssel und neue Werte (ein neuer Platz, eine neue Rolle, Grundlage,
  Anlagenart oder ein neuer Belegcode) können ohne neue Version erscheinen.
  Ignoriere Schlüssel und Werte, die du nicht kennst.
- Innerhalb einer Version behält ein Schlüssel Namen, Typ und Bedeutung. Einen
  Schlüssel zu entfernen oder umzubenennen, seinen Typ zu ändern oder zu
  ändern, was der Zustand bedeutet, erhöht die Version; die alten Schlüssel
  bleiben dann mindestens ein stabiles Release lang erhalten.
- Handle nur auf Grundlage von Komponenteneinträgen, deren `basis` `rule`,
  `observed`, `documented` oder `expected` ist. Ein Eintrag mit der
  Grundlage `name` dient der Anzeige; sein Name sagt nie, was eine Komponente
  tut.
- Die Anlagenschlüssel (`contract_version`, `plant_kind`,
  `plant_kind_evidence`, `fuel`, `cascade`, `heat_source_type`,
  `heat_pump_type`, `components`, `components_source` und
  `components_table_version`) gelten auch, solange der Zustand `unknown`
  ist: Eine Anlage, deren Art bekannt ist, die aber kein
  Wärmeerzeugermodul und keine Komponente am Platz des Wärmeerzeugers nennt,
  zum Beispiel ein Kessel, bekommt den Sensor für diese Schlüssel mit dem
  Zustand `unknown`. Lies die Schlüssel der Modulliste (`heat_generators`,
  `primary`, `outdoor_unit`, `source`, `known`, `state_basis`) nur,
  solange der Zustand ein echter Wert ist. Solange die Entität `unavailable`
  ist, lies nichts.

| Attribut | Inhalt |
|---|---|
| `contract_version` | `1` |
| `state_basis` | `product_name`, wenn der Zustand der Produktname eines Moduls ist; `component_type`, wenn kein Modul einen Produktnamen hat und der Zustand der Name der Komponente am Platz des Wärmeerzeugers ist (zum Beispiel `CUHP`); `null` ohne beides |
| `plant_kind` | `heat_pump`, `hybrid`, `boiler`, `ventilation`, `none` oder `null` (siehe [Anlagenart](system-components.md#anlagenart)) |
| `plant_kind_evidence` | Die Belege für `plant_kind` als feste Codes, zum Beispiel `reported_heat_source_type` oder `hybrid_manager_component` (Liste auf derselben Seite). Der Code `stored` (eine nach einem Neustart aus der gespeicherten Zeile übernommene Eingabe) erscheint nur in den Diagnosedaten, ein Neustart ändert den Sensor also nicht. |
| `fuel` | `gas`, `oil` oder `unknown` für einen Kessel oder eine Hybridanlage, sonst `null` |
| `cascade` | `true` für eine Wärmepumpenkaskade, `false` für eine Anlage mit einer Wärmepumpe, `null`, wenn der Anlagentyp es nicht verrät |
| `components` | Ein Eintrag je Komponente, sortiert nach Platznummer, Typnummer und Produktname (höchstens 32): `place` (Platzschlüssel, `null` für einen unbekannten Platz), `place_number` (der Platz wie gemeldet), `type_number` (die Typnummer wie gemeldet), `type_name` (der Name in der Komponententabelle, `null` ohne einen), `role` (nur aus einem Eintrag mit der Grundlage `rule`, `observed`, `documented` oder `expected`, sonst `null`), `basis` und `product_name` (`null` ohne einen). Die eigenen Zeilen des Gateways (Platz 72 oder 75, Typ 17) und Zeilen ohne gültigen Typ (0) entfallen. Keine Versionen, keine Seriennummern. Dieses Attribut wird nicht im Verlauf aufgezeichnet. |
| `components_source` | `cloud` oder `local`: welcher Zugang `components` geliefert hat; `null` ohne Liste oder ohne gültige Komponententabelle |
| `components_table_version` | Version der Komponententabelle `system_components.json`; `null`, wenn die Tabelle fehlt oder fehlerhaft ist (dann bleibt `components` leer, und der Zustand ist nie ein Komponentenname) |
| `heat_pump_type` | Der Wärmepumpentyp, den die Wärmeerzeuger melden (`heatPumpType`): `air_water`, `exhaust_air_water` (eine Abluftwärmepumpe), `brine_water` (eine Flüssigkeitsquelle) oder `water_water`; `null` ohne einen oder wenn zwei Wärmepumpen verschiedene Typen melden. `heat_source_type` bleibt, wie er ist (`air` auch für eine Abluftwärmepumpe). Aus den Eingaben des Anlagenmodells übernommen, ein Neustart ändert ihn also nicht. Abluftwärmepumpen sind nur mit simulierten Daten getestet |

Eine Anlage, die kein Wärmeerzeugermodul nennt, zum Beispiel eine
iCom-Wärmepumpe, bekommt den Sensor ebenfalls. Sein Zustand ist dann der Name
der Komponente am Platz des Wärmeerzeugers; bei mehreren kommt zuerst eine
mit Rolle, dann die kleinste Typnummer. Eine iCom-Wärmepumpe, die ihren
Wärmeerzeuger als Wärmepumpe meldet, zeigt (gekürzt):

```yaml
state: CUHP
heat_generators: []
known: false
heat_source_type: null
contract_version: 1
state_basis: component_type
plant_kind: heat_pump
plant_kind_evidence: [reported_heat_source_type]
fuel: null
cascade: null
components:
  - place: heat_generator_control
    place_number: 8
    type_number: 172
    type_name: CUHP
    role: heat_source
    basis: observed
    product_name: null
  - place: system_controller
    place_number: 16
    type_number: 158
    type_name: MID
    role: system_controller
    basis: observed
    product_name: null
components_source: cloud
components_table_version: 3
heat_pump_type: null
```

Getestet mit einem Testfall in der Form der Komponentenliste einer echten
iCom-Wärmepumpe; an einer echten iCom-Wärmepumpe noch nicht bestätigt.

Auf der Installation des Beispiels oben lauten die neuen Schlüssel
`contract_version: 1`, `state_basis: product_name`, `plant_kind: heat_pump`
mit den Belegen `reported_heat_pump_type`, `reported_heat_source_type` und
`reported_system_type`, `cascade: false`, und es gibt drei Komponenten: die
Inneneinheit und die Außeneinheit an Platz 8 und den Systemregler an
Platz 16.

### Firmware-Update

Jedes Cloud-Gateway bekommt eine Update-Entität **Firmware**, nur lesbar. Sie
zeigt die installierte Gateway-Firmware und, wenn die Cloud ein Update
anbietet, dessen Version und einen Link zu den Versionshinweisen
(`release_url`, in der Sprache von Home Assistant, sonst Englisch, sonst der
erste Link). Die Integration ruft die Versionshinweise nie ab und installiert
nie: Die Entität hat keine Installationsfunktion. Das Installieren bleibt
normalerweise in der Bosch- oder Buderus-App: Ein Update unterbricht Gateway
und Heizungsanlage eine Weile, kann ändern, was der lokale Zugang anbietet,
und eine Installationsaktion in Home Assistant könnte von einer Automation
gestartet werden. Zwei getrennte Bedienelemente, beide standardmäßig
deaktiviert (*Konfiguration*), tun, was das Menü der App tut, nur wenn du sie
benutzt (erwartet, an einem echten Gerät ungetestet):

- **Gateway-Update starten** (Taste) startet das angebotene Update mit einer
  Anfrage. Sie ist nur verfügbar, solange ein Update angeboten wird
  (`waiting` oder `denied`); eine Ablehnung wird gemeldet, nichts wird
  wiederholt. Nach einem Druck bleibt sie für diese Version bis zur nächsten
  regulären Abfrage der Liste nicht verfügbar. Home Assistant startet nie von
  selbst ein Update.
- **Automatische Gateway-Updates** (Schalter) schaltet die automatischen
  Updates des Gateways über den Firmware-Update-Dienst der Cloud, nie über
  `/gateway/update/enabled`. Er existiert nur, wo die Liste die Einstellung
  als änderbar meldet. Das Schalten sendet eine Anfrage und liest die Liste
  erneut (nach 2, 4 und 8 Sekunden), bis sie die neue Einstellung zeigt; sonst
  meldet er, dass die Änderung nicht bestätigt wurde. Die Attribute sind `auto_update_enabled`
und `auto_update_changeable` (die eigene automatische Aktualisierung des
Gateways) und `update_state`, der Zustand, den die Cloud für das Update
meldet (`waiting`, `denied`, `approved`, `none`, `unknown` oder ein
anderer gemeldeter Wert, wie er ist). `waiting` und `denied` zählen als
angebotenes Update und `approved` als Update, das gerade installiert wird,
jeweils nur mit einer anderen Version als der installierten (erwartet,
ungetestet). `none`, `unknown` und jeder andere Zustand lassen die Entität
aktuell und werden nur in `update_state` angezeigt. Ohne Version in der
Liste zeigt die Entität die Firmwareversion, die das Gateway meldet.

Die Liste ist kein Ressourcenpfad. Sie wird einmal etwa zehn Minuten nach dem
Start gelesen (je Gateway über drei Minuten verteilt), dann alle sechs
Stunden, ohne eigene Wiederholung; die Pause nach einer Anfragebegrenzung gilt
wie für jede Anfrage, und eine Runde, während die Cloud pausiert oder nicht
erreichbar ist, sendet nichts und schaut nach einer Stunde wieder. Ein
Gateway, das die Liste verweigert (HTTP 403, 404 oder 405) oder nicht nennt,
bekommt keine Entität, oder eine bestehende wird nicht verfügbar; es wird
dann einmal am Tag gelesen. Eine Antwort in unerwarteter Form macht die
Entität ebenfalls nicht verfügbar. Die letzte Antwort wird 13 Stunden nach
dem Lesen angezeigt. Nach einem Neustart von Home Assistant zeigt die Entität
bis zum ersten neuen Lesen die Antwort, die sie von vorher behalten hat,
wiederum nur innerhalb dieser 13 Stunden; eine ältere oder fehlende Antwort
lässt sie bis dahin nicht verfügbar. Die Funktion ist nur mit simulierten
Antworten getestet und an einem echten Gerät erwartet, ungetestet.

Manche K40-Gateways liefern die Statuspfade oben, ohne sie im
PointT-Referenzbaum aufzuführen. Die Integration fragt bei der Erkennung nur
diese begrenzte, dokumentierte Menge ab. Nicht unterstützte Pfade werden
übergangen und nicht in die wiederkehrende Abfrage aufgenommen. Bekannte
Array- und mehrteilige Entitäten werden aus ihrem stabilen Schema definiert,
ein leerer Startwert lässt eine Entität also nicht für die gesamte Sitzung von
Home Assistant verschwinden.

## Heizkreise

<a id="heating-circuits"></a>

Die bestätigte Installation legt 14 Kernentitäten an. Optionale Fähigkeiten
fügen nur dann Entitäten hinzu, wenn das Gateway sie liefert. Ein leerer
optionaler Name ergibt keine Entität; ein eingestellter Name wird dynamisch
hinzugefügt.

| Entität | HA-Typ | PointT-Ressource | PointT meldet beschreibbar | In HA steuerbar | Abfrage |
|---|---|---|:---:|:---:|---:|
| Aktives Zeitprogramm | Sensor; Auswahl mit mindestens zwei Werten (ein nicht lesbares Programm A oder B fehlt, das aktuelle bleibt) | `/heatingCircuits/{hc}/activeSwitchProgram` | Ja | Ja, A/B und jeder weitere Wert, den das Gateway aufführt, etwa `hp_optimized` („Kein Zeitprogramm“, erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Freigabe Zeitprogramm B | Auswahl (Konfiguration, deaktiviert) | `/heatingCircuits/{hc}/switchPrograms/enableB` | Ja | Ja, die angebotenen Werte (erwartet, ungetestet); danach wird das aktive Zeitprogramm erneut gelesen | 5 min; Rücklesen nach einer Änderung |
| Regelungsart | Sensor und Auswahl (deaktiviert), nicht bei Raumreglern | `/heatingCircuits/{hc}/controlType` | Ja | Ja, die angebotenen Werte außer `ISRC` (erwartet, ungetestet); siehe [Heizungsbedienung](heating-controls.md#heizkurve-raumeinfluss-und-regelungsart-eines-kreises) | 5 min; Rücklesen nach einer Änderung |
| Wunschtemperatur | Sensor | `/heatingCircuits/{hc}/currentRoomSetpoint` | Nein | Nein | 60 s |
| Aktueller Heiz-/Kühlstatus | Sensor | `/heatingCircuits/{hc}/currentSuWiMode` | Nein | Nein | 60 s |
| Heiz-/Kühlbetrieb | Sensor | `/heatingCircuits/{hc}/heatCoolMode` | Nein | Nein | 60 s |
| Heizsystem | Diagnosesensor | `/heatingCircuits/{hc}/heatingType` | Nein | Nein | nur beim Start |
| Taupunkt (berechnet) | Abgeleiteter Temperatursensor | `roomtemperature` + `actualHumidity` | Nein | Nein | mit beiden 60-s-Eingängen |
| Manueller Sollwert | Sensor und Zahlen-Bedienelement | `/heatingCircuits/{hc}/manualRoomSetpoint` | Ja | Ja | 5 min; Rücklesen nach einer Änderung |
| Maximale Vorlauftemperatur | Sensor (deaktiviert) und Zahlen-Bedienelement (deaktiviert) | `/heatingCircuits/{hc}/maxFlowTemp` | Ja | Ja; ganze Grad (Celsius) | 5 min; gestaffeltes Rücklesen nach einer Änderung |
| Vorlauf-Solltemperatur (nur wo der Kreis sie in °C meldet; nicht jede Gateway-Firmware meldet sie) | Diagnosesensor, °C | `/heatingCircuits/{hc}/targetSupplyTemp` | Nein | Nein | 60 s, mit dem Vorlauf-Sollwert Heizen; 5 min, wo die Cloud beide als beschreibbar meldet |
| Vorlauf-Sollwert Heizen (wie oben; erwartet, an einer echten Installation ungetestet) | Diagnosesensor, °C | `/heatingCircuits/{hc}/heatingFlowSetpoint` | Nein | Nein | 60 s; 5 min, wo die Cloud ihn als beschreibbar meldet |
| Name (nur wenn eingestellt) | Diagnosesensor | `/heatingCircuits/{hc}/name` | Ja | Nein | 5 min (15 min, solange alle seine Entitäten deaktiviert sind); nur beim Start, wenn als nur lesbar gemeldet |
| Kreisname | Text-Bedienelement (deaktiviert) | `/heatingCircuits/{hc}/name` | Nur bei K30/K40 mit bekannter `valueConfig`-Kodierung | Ja (erwartet, ungetestet) | 5 min (15 min, solange alle seine Entitäten deaktiviert sind); Rücklesen nach einer Änderung |
| Betriebsart | Sensor und Auswahl | `/heatingCircuits/{hc}/operationMode` | Ja | Ja | 5 min; gestaffeltes Rücklesen nach einer Änderung |
| Betriebsstatus | Sensor | `/heatingCircuits/{hc}/overallStatus` | Nein | Nein | 60 s |
| Art des Zeitprogramms | Sensor | `/heatingCircuits/{hc}/switchProgramMode` | Ja | Im Zeitprogrammdialog nach einer Bestätigung (erwartet, ungetestet) | 5 min |
| Name Zeitprogramm A | Sensor | `/heatingCircuits/{hc}/switchPrograms/nameA` | Ja | Nein | 5 min |
| Zeitprogramm A (B) | Diagnose-Enum-Sensor; ein Programm mit Temperaturen (`absolute`) ist ein Temperatursensor | `/heatingCircuits/{hc}/switchPrograms/A` | Ja; aktiviert, wenn das Gateway es als beschreibbar meldet (nur bei der ersten Registrierung) | Ja, unter Konfigurieren und mit der Aktion `set_switch_points` | 15/30 min; geplante Stufe jede Minute lokal neu berechnet; Rücklesen nach einer Änderung |
| Name des Zeitprogramms A (B) | Text-Bedienelement (standardmäßig aktiviert) | `/heatingCircuits/{hc}/switchPrograms/nameA` | Nur mit bekannter `valueConfig`-Kodierung, nicht bei iCom | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Zeitprogramm Kühlen | Diagnose-Enum-Sensor (`on`/`off`) | `/heatingCircuits/{hc}/cooling/switchPrograms/A` | Ja, wenn beschreibbar | Ja, wenn Grenzen und die Kühlstufe `on` gemeldet werden (erwartet, ungetestet) | 15/30 min |
| Heiztemperatur | Sensor und Zahlen-Bedienelement | `/heatingCircuits/{hc}/temperatureLevels/comfort2` | Ja | Ja | 5 min; Rücklesen nach einer Änderung |
| Absenktemperatur | Sensor und Zahlen-Bedienelement | `/heatingCircuits/{hc}/temperatureLevels/eco` | Ja | Ja | 5 min; Rücklesen nach einer Änderung |
| Sommer-/Winterumschaltung | Sensor (deaktiviert) und Auswahl | `/heatingCircuits/{hc}/suWiSwitchMode` | Ja | Ja, nicht bei Raumreglern (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Heizgrenze Außentemperatur | Sensor (deaktiviert) und Zahlen-Bedienelement | `/heatingCircuits/{hc}/suWiThreshold` | Ja | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Kühlen: Raum-Solltemperatur | Sensor und Zahlen-Bedienelement (standardmäßig aktiviert) | `/heatingCircuits/{hc}/cooling/roomTempSetpoint` | Ja | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Kühlen: Außentemperaturgrenze | Sensor (deaktiviert) und Zahlen-Bedienelement (standardmäßig aktiviert), nur solange Kühlen angeboten wird | `/heatingCircuits/{hc}/cooling/outdoorThreshold` | Ja | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Abwesenheitstemperatur | Sensor (deaktiviert) und Zahlen-Bedienelement | `/heatingCircuits/{hc}/awayTemperature` oder `.../temperatureLevels/awayTemperature` | Ja | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Kühltemperatur | Sensor (deaktiviert) und Zahlen-Bedienelement (standardmäßig aktiviert) | `/heatingCircuits/{hc}/cooling/temperatureLevels/on` | Ja | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Boost | Sensor (deaktiviert) und Schalter (standardmäßig aktiviert; auch die Voreinstellung *Boost* des Thermostats), nur wenn genau die Werte `on` und `off` angeboten werden, nicht bei Raumreglern | `/heatingCircuits/{hc}/boostMode` | Ja | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Boost-Dauer | Sensor (deaktiviert) und Zahlen-Bedienelement (standardmäßig aktiviert), nur mit Grenzen | `/heatingCircuits/{hc}/boostDuration` | Ja | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Boost-Temperatur | Sensor (deaktiviert) und Zahlen-Bedienelement (standardmäßig aktiviert), nur mit Grenzen | `/heatingCircuits/{hc}/boostTemperature` | Ja | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Kühlen: Betriebsart | Sensor und Auswahl (standardmäßig aktiviert), nur mit den angebotenen Betriebsarten `off`, `manual`, `auto` | `/heatingCircuits/{hc}/cooling/operationMode` | Ja | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Kühlen: Regelungsart | Sensor (deaktiviert) | `/heatingCircuits/{hc}/cooling/controlType` | Ja | Nein | 5 min |
| Sollwertoptimierung | Sensor (deaktiviert) und Schalter (standardmäßig aktiviert), nicht bei Raumreglern | `/heatingCircuits/{hc}/setpointOptimization` | Ja | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Fenster-offen-Erkennung | Schalter (deaktiviert), nur wenn der Pfad gefunden wird, nicht bei Raumreglern | `/heatingCircuits/{hc}/openWindowDetection/enabled` | Ja | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Kühlbeginn Außentemperatur (Kreis) | Zahlen-Bedienelement (deaktiviert), nur wenn der Pfad gefunden wird | `/heatingCircuits/{hc}/suWiCoolingThreshold` | Ja | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Heizkurve Fußpunkt | Sensor (deaktiviert) und Zahlen-Bedienelement, nur wenn beschreibbar mit Grenzen, nicht bei Raumreglern | `/heatingCircuits/{hc}/heatCurveMin` | Ja (iCom) | Ja, nie über dem Endpunkt (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Heizkurve Endpunkt | Sensor (deaktiviert) und Zahlen-Bedienelement, nur wenn beschreibbar mit Grenzen, nicht bei Raumreglern | `/heatingCircuits/{hc}/heatCurveMax` | Ja (iCom) | Ja, nie unter dem Fußpunkt (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Raumeinfluss | Sensor (deaktiviert) und Zahlen-Bedienelement (K), nur wenn beschreibbar mit Grenzen, nicht bei Raumreglern; 0 bedeutet kein Raumeinfluss und zeigt unbekannt mit `reported_state: off` (im Steuerdialog „Aus“); 0 lässt sich nur setzen, wo das Gateway das Minimum 0 meldet | `/heatingCircuits/{hc}/roomInfluence` | Ja (iCom) | Ja (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |

Die Auswahl wird nur angelegt, wenn der Heizkreis aktuell den Typ
`stringValue`, die Beschreibbarkeit und alle drei erlaubten Rohwerte `off`,
`manual` und `auto` meldet. Eine Änderung wird genau einmal per PUT
gesendet und gilt erst als erfolgreich, wenn ein getrenntes GET denselben
Wert liefert. Weil die echte K40-Anlage schnell aufeinanderfolgende
Änderungen verzögert gemeldet hat, führt die Integration bis zu drei
gestaffelte Rücklese-Prüfungen durch. Das PUT wiederholt sie nie. Die Folge
Manuell → Auto → Manuell wurde bestätigt.

Der nur lesbare Sensor für die Art des Zeitprogramms erkennt alle drei
bekannten Arten: `level` wird als **Temperaturniveau** angezeigt, `levels`
als **Temperaturniveaus** und `absolute` als **Frei einstellbare
Temperaturen**. Letzteres bedeutet, dass jeder Zeitabschnitt eine
unabhängig gewählte Temperatur verwenden kann. Die Schaltpunkte eines
Programms änderst du unter **Konfigurieren** (Zeitprogramme) oder mit der
Aktion `set_switch_points` an seinem Zeitprogramm-Sensor; siehe
[Heizungsbedienung](heating-controls.md). Das Ändern von Warmwasserprogramm A
wurde an einer echten Installation bestätigt; die anderen Programme sind
erwartet, ungetestet.

Die Zeitprogramm-Sensoren zeigen die Stufe, die Programm A (oder B) für die
aktuelle Ortszeit plant. Ein Sensor ist aktiviert, wenn das
Gateway sein Programm bei seiner ersten Registrierung als beschreibbar meldet,
damit Dialog und Aktion ein Ziel haben; der Sensor eines nur lesbaren
Programms ist standardmäßig deaktiviert, und ein bestehender Eintrag behält
seine Aktivierung. Ihre Attribute listen die Schaltpunkte je Wochentag als
lokale Uhrzeiten (`HH:MM level`), die Grenzen gesamt und je Tag und das vom
Gerät gemeldete Zeitraster. Diese berechneten Werte bestätigen nicht, welches
Programm gewählt ist oder ob Handbetrieb, ein Urlaub oder eine andere
Übersteuerung aktiv ist. Für den vom Regler gemeldeten Zustand nutze die
getrennten Entitäten für Betriebszustand und aktuellen Sollwert.

Die Berechnung verwendet die Zeitzone des Gateways, wenn sie sich auflösen
lässt, sonst die in Home Assistant eingestellte Zeitzone. Sie läuft jede
Minute lokal, schreibt den Zustand nur, wenn sich die Stufe ändert, und
stellt keine Cloud-Anfrage. Bei einer Zeitumstellung wertet sie das Programm
für die neue Ortszeit neu aus, einschließlich einer übersprungenen oder
wiederholten Stunde. Diese Berechnung ist durch Softwaretests abgedeckt; das
Verhalten des Reglers bei Zeitumstellungen wurde nicht an echten Geräten
bestätigt.

Ein Programm in unerwarteter Form, ohne Schaltpunkte oder mit einem
unbekannten Sollwertbezug legt keinen Sensor an. Ein bestehender Sensor wird
unbekannt, bis wieder ein gültiges Programm gelesen wird, wobei seine
Identität, sein eigener Name und seine Aktivierungseinstellungen erhalten
bleiben, auch über einen Neustart hinweg. Neue gültige Stufenschlüssel
aktualisieren die Enum-Optionen während der normalen Abfrage; Schlüssel ohne
Übersetzung werden wie gemeldet angezeigt. Auf der Referenz-WLW186i erlaubte
die Heizung zwei und das Warmwasser sechs Schaltpunkte pro Tag in einem
15-Minuten-Raster.

Andere enum-artige Diagnosewerte werden aus ihren genauen
PointT-Schreibweisen normalisiert. Dazu gehören Regelungsarten für Heizen und
Kühlen, Warmwasser nach dem Heizprogramm, Varianten von Wärmepumpe und
Wärmeerzeuger, Anlagenaufbauten, die Aktivität des Energiemanagements und
der PV-Kontaktstatus. Unbekannte künftige Werte bleiben sicher nicht
verfügbar, bis ihre Bedeutung bekannt ist.

Der berechnete Taupunkt wird nur angelegt, wenn derselbe Heizkreis sowohl
`/heatingCircuits/{hc}/roomtemperature` in °C als auch
`/heatingCircuits/{hc}/actualHumidity` in Prozent bereitstellt. Er verwendet
die Magnus-Formel mit `a = 17.62` und `b = 243.12 °C`, verursacht keine
zusätzlichen Cloud-Anfragen und wird nicht verfügbar, wenn eine der Quellen
nicht verfügbar ist. Seine Attribute zeigen die beiden Quellmesswerte und die
Formelkonstanten. Er ist nicht der Kühlvorlauf-Sollwert des Reglers und
berücksichtigt keinen unbekannten Sicherheitsabstand des Installateurs.

## Warmwasser

<a id="domestic-hot-water"></a>

Diese 16 Kernentitäten werden für jeden verfügbaren Warmwasserkreis angelegt.
Optionale Werte der Frischwasserstation und des Service kommen nur hinzu,
wenn sie gemeldet werden.

Ein Kreis meldet oft genau 0 als Warmwasser-Isttemperatur, obwohl er den Wert
als verfügbar kennzeichnet: ein Durchlauferhitzer ohne Speicher
(`hotWaterSystem` `instant`) und, wie für eine Speicheranlage hinter einem
Raumregler gemeldet, ein Speicher, dessen Fühler nicht angeschlossen ist. Ein
Speicher hat nie 0 °C, diese 0 ist also der fehlende Fühler: Sensor und
Warmwasserbereiter zeigen die Temperatur als unbekannt, gleich, was das
Warmwassersystem meldet. Ein echter Wert über 0 wird angezeigt, wie er ist.

Die Extra-Warmwasser-Dauer eines KM200 mit einem RC300 wurde mit der Einheit
`mins` und Grenzen wie 225 bis 960 gemeldet, was nach Einheiten von einer
fünfzehntel Minute aussieht (15 Minuten = 225, eine Stunde = 900). Der
Maßstab ist unklar, und ich rechne nichts um. Liegt die untere Grenze in
`mins` bei 120 oder mehr, wird das Zahlen-Bedienelement deaktiviert
angelegt, damit nichts versehentlich geschrieben wird; der Sensor zeigt den
Wert wie gemeldet. Ich suche jemanden mit einem solchen Gerät, der prüfen
kann, was ein geschriebener Wert bewirkt.

Die Extra-Warmwasser-Dauer verwendet volle Stunden, wo die
kürzeste Dauer der Anlage 60 Minuten oder mehr beträgt (die K40: 60 bis 2.880
Minuten), und bei Anlagen mit einem HMI800 HP Light (Komponententyp 240 in
`/system/info`): Das Bedienelement reicht von der ersten bis zur letzten
vollen Stunde innerhalb der gemeldeten Grenzen in Schritten von 60 Minuten,
und ein anderer Wert wird abgewiesen, bevor etwas gesendet wird, auch in
**Anlage bedienen**. Andere Anlagen behalten 15-Minuten-Schritte. Ein Wert
außerhalb der vollen Stunden wird weiterhin angezeigt, wie er ist.

Bei einem Kombikessel (die Art, die der Warmwasserbereiter zeigt: `dhwType`
`COMBI` in beliebiger Groß-/Kleinschreibung), der eine beschreibbare
Extra-Warmwasser-Dauer meldet, die jetzt 60 Minuten annimmt, setzt das
Einschalten von Extra-Warmwasser zuerst 60 Minuten und startet es dann, jeweils
einmal geschrieben und zurückgelesen (erwartet, ungetestet). Wird die Dauer
abgewiesen oder nicht bestätigt, wird nichts gestartet: Das ist mir lieber als
ein Start mit unbekannter Dauer. Andernfalls wird nur der Start geschrieben,
und die eigene Dauer des Kessels gilt.

Nachdem eine Warmwassertemperatur über 60 °C bestätigt wurde, zeigt Home
Assistant einen dauerhaften Hinweis auf die Verbrühungsgefahr; der Wert wird
wie eingestellt gespeichert (siehe [PointT-Warmwasser](pointt-hot-water.md)).

| Entität | HA-Typ | PointT-Ressource | PointT meldet beschreibbar | In HA steuerbar | Abfrage |
|---|---|---|:---:|:---:|---:|
| Warmwasser-Isttemperatur | Sensor | `/dhwCircuits/{dhw}/actualTemp` | Nein | Nein | 60 s |
| Extra-Warmwasser | Sensor und Schalter | `/dhwCircuits/{dhw}/charge` | Ja | Ja | 5 min; Rücklesen nach einer Änderung |
| Dauer Extra-Warmwasser | Sensor und Zahlen-Bedienelement | `/dhwCircuits/{dhw}/chargeDuration` | Ja | Ja; Schritte von 15 Minuten, volle Stunden ab einem Minimum von 60 Minuten oder mit einem HMI800 HP Light | 5 min; Rücklesen nach einer Änderung |
| Restzeit Extra-Warmwasser | Sensor | `/dhwCircuits/{dhw}/chargeRemainingTime` | Nein | Nein | 60 s |
| Aktueller Sollwert | Sensor; Temperatur, die der Warmwasserbereiter zeigt | `/dhwCircuits/{dhw}/currentSetpoint` | Nein (bei jedem bekannten Gateway) | Nur wo als beschreibbar gemeldet: über den Warmwasserbereiter und eine Taste zum Zurücksetzen, standardmäßig deaktiviert (erwartet, ungetestet) | 60 s |
| Aktuelles Temperaturniveau | Sensor | `/dhwCircuits/{dhw}/currentTemperatureLevel` | Nein | Nein | 60 s |
| Name | Diagnosesensor | `/dhwCircuits/{dhw}/name` | Ja | Nein | 5 min (15 min, solange alle seine Entitäten deaktiviert sind); nur beim Start, wenn als nur lesbar gemeldet |
| Kreisname | Text-Bedienelement (deaktiviert) | `/dhwCircuits/{dhw}/name` | Nur bei K30/K40 mit bekannter `valueConfig`-Kodierung | Ja (erwartet, ungetestet) | 5 min (15 min, solange alle seine Entitäten deaktiviert sind); Rücklesen nach einer Änderung |
| Aktives Zeitprogramm | Sensor (deaktiviert) und Auswahl (standardmäßig aktiviert) | `/dhwCircuits/{dhw}/activeSwitchProgram` | Wo gemeldet (iCom: einmal je Kreis abgefragt) | Ja, A/B (erwartet, ungetestet) | 5 min; Rücklesen nach einer Änderung |
| Betriebsart | Sensor und Auswahl | `/dhwCircuits/{dhw}/operationMode` | Ja | Ja | 5 min; Rücklesen nach einer Änderung |
| Betriebsstatus | Sensor | `/dhwCircuits/{dhw}/overallStatus` | Nein | Nein | 60 s |
| Temperaturabsenkung bei Störung | Sensor und Schalter | `/dhwCircuits/{dhw}/reduceTempOnAlarm` | Ja | Ja | 5 min; Rücklesen nach einer Änderung |
| Solltemperatur Extra-Warmwasser | Sensor und Zahlen-Bedienelement | `/dhwCircuits/{dhw}/singleChargeSetpoint` | Ja | Ja | 5 min; Rücklesen nach einer Änderung |
| Thermische Desinfektion | Sensor | `/dhwCircuits/{dhw}/tdMode` | Nein | Nein | 60 s |
| Modus thermische Desinfektion (nur wo das Gateway die Betriebsart als schreibbar mit mindestens zwei Werten meldet, der aktuelle darunter; deaktiviert; ein bestätigtes Ausschalten zeigt den Legionellen-Hinweis, Einschalten entfernt ihn) | Auswahl | `/dhwCircuits/{dhw}/tdMode` | Ja | Ja | 60 s |
| Startschwelle Eco+ | Sensor und Zahlen-Bedienelement | `/dhwCircuits/{dhw}/temperatureLevels/eco` | Ja | Ja | 5 min; Rücklesen nach einer Änderung |
| Startschwelle Komfort | Sensor und Zahlen-Bedienelement | `/dhwCircuits/{dhw}/temperatureLevels/high` | Ja | Ja | 5 min; Rücklesen nach einer Änderung |
| Startschwelle Eco | Sensor und Zahlen-Bedienelement | `/dhwCircuits/{dhw}/temperatureLevels/low` | Ja | Ja | 5 min; Rücklesen nach einer Änderung |
| Sollwert Stufe Aus | Sensor | `/dhwCircuits/{dhw}/temperatureLevels/off` | Nein | Nein | 15 min |
| Zeitprogramm A | Diagnose-Enum-Sensor | `/dhwCircuits/{dhw}/switchPrograms/A` | Ja; aktiviert, wenn das Gateway es als beschreibbar meldet (nur bei der ersten Registrierung) | Ja, unter Konfigurieren und mit der Aktion `set_switch_points` | 15/30 min; geplante Stufe jede Minute lokal neu berechnet; Rücklesen nach einer Änderung |
| Zeitprogramm Warmwasser (WDDW2) | Diagnose-Temperatursensor (`off` → kein Wert, Attribut `scheduled: off`) | `/dhwCircuits/dhw1/switchPrograms/program1` | Ja, wenn beschreibbar | Ja, mit Grenzen und dem Bereich von `manualSetpoint` (erwartet, ungetestet) | 15/30 min |
| Zeitprogramm Heizen / Kühlen (Zone) | Diagnose-Temperatursensoren | `/zones/{zone}/switchPrograms/heating`, `.../cooling` | Ja, wenn beschreibbar | Ja, mit Grenzen, Bereich und Schrittweite (erwartet, ungetestet) | 15/30 min |
| Zeitprogramm Lüftung | Diagnose-Enum-Sensor | `/ventilation/zone1/switchPrograms/cp` | Ja, wenn beschreibbar | Ja, mit den in `ventilationLevels` aufgeführten Stufen (erwartet, ungetestet) | 15/30 min |
| Startzeit der thermischen Desinfektion (K30/K40 in der Cloud; deaktiviert; eine Uhrzeit wie 03:30 mit den Minuten im Attribut `minutes_after_midnight`, ohne Einheit und ohne Statistik; in einer anderen Einheit als Minuten zeigt sie unbekannt) | Diagnosesensor | `/dhwCircuits/{dhw}/tddayTime` | Keine Annahme | Nein (nur angezeigt) | 1 h |
| Tag der thermischen Desinfektion (K30/K40 in der Cloud; deaktiviert; ein Wochentag oder täglich) | Diagnosesensor, Zustand | `/dhwCircuits/{dhw}/tdweekDay` | Keine Annahme | Nein (nur angezeigt) | 1 h |
| Lüftungsstufe: Feuchteschutz, Reduzierte Lüftung, Nennlüftung, Intensivlüftung, Bedarfslüftung, Aus (K30/K40 in der Cloud; deaktiviert; der Luftvolumenstrom jeder Stufe in der gemeldeten Einheit, meist %, bei manchen Geräten m³/h; ohne Statistik) | Diagnosesensoren | `/ventilation/{zone}/ventilationLevels/{min,red,nom,max,dem,off}` | Keine Annahme | Eine Zahl für jede Stufe, die als beschreibbar mit beiden Grenzen gemeldet wird (deaktiviert, siehe [Lüftung](heating-controls.md#lüftung-betriebsart-und-filterlaufzeit)) | 1 h |

Zahlen-Bedienelemente verwenden das vom Gateway gemeldete Minimum und
Maximum. Sie werden nur angelegt, wenn beide Grenzen vollständig sind und in
einem weiten Plausibilitätsbereich liegen: −30 bis 100 °C (für °F und K
umgerechnet) für Temperaturen und 0 bis 2.880 Minuten für Dauern. Der Bereich
weist nur beschädigte Metadaten ab, etwa ein Platzhalter-Maximum von
6.553,5 °C; er schreibt keine Grenzen eines Referenzgeräts vor.
Heizkreis-Sollwerte verwenden die an einer echten Installation bestätigte
Schrittweite von 0,5 °C. PointT meldet für Warmwassertemperaturen keine
Schrittweite; ein Test an einem echten Gerät mit 0,5 °C wurde zunächst nicht
bestätigt und erschien später auf das nächste ganze Grad gerundet. Alle
Bedienelemente für Warmwassertemperaturen verwenden daher eine Schrittweite
von 1 °C (die Warmwassertemperatur eines Raumreglers, der keine Schrittweite
meldet, verwendet 0,5 °C, siehe [Raumregler](room-controllers.md)). Weil das
Gateway diese Celsius-Sollwerte rundet, wird ein Wert außerhalb dieses
Rasters (zum Beispiel 52,5 °C für Warmwasser oder 20,3 °C für einen Heizkreis)
abgewiesen, bevor etwas gesendet wird; das gilt für jede Schreibweise von
Grad Celsius, die das Gateway melden kann (`C`, `°C`, `Celsius` …). Ein
Befehl an Thermostat oder Warmwasserbereiter in °F wird auf den nächsten
Rasterwert gesetzt; ein Wert innerhalb der Grenzen bleibt
innerhalb dieser Grenzen: Wo ein gemeldetes Maximum oder Minimum selbst nicht
auf dem Raster liegt, wird der letzte Rasterwert innerhalb dieser Grenze
geschrieben, statt den Befehl abzuweisen. Die Temperatur-Zahlen folgen
derselben Regel. Andere Bedienelemente nehmen weiterhin jeden Wert innerhalb
der Grenzen des Gateways an.

Das Bedienelement für die maximale Vorlauftemperatur übernimmt Minimum und
Maximum, die jedes einzelne Gateway meldet, statt den an einer echten
Installation beobachteten Bereich von 30–60 °C vorauszusetzen. Der weite
Plausibilitätsbereich oben weist nur offensichtlich beschädigte Metadaten ab.
Das Bedienelement verwendet Schritte von ganzen Grad und ist standardmäßig
deaktiviert, weil es eine Grenze auf Installateurebene ist und kein
alltäglicher Sollwert.

Die K40 referenzierte auch Stopptemperaturen (`highStop`, `lowStop`,
`ecoStop`) und Ladedifferenzen (`highChargingDelta`, `lowChargingDelta`,
`ecoChargingDelta`), aber PointT lieferte für sie HTTP 403. Sie können nicht
als Entitäten in Home Assistant bereitgestellt werden, obwohl sie im lokalen
Expertenmenü sichtbar sind.

Die PointT-Stufen und die Namen der App gehören so zusammen: `eco` ist Eco+,
`low` ist Eco und `high` ist Komfort, in der Betriebsartauswahl, der
Warmwasserentität und den drei Startschwellen. Eine Startschwelle ist die
Warmwassertemperatur, unter der die Wärmepumpe in dieser Stufe eine Ladung
startet; der Regler nennt sie Starttemperatur, und ihre Stopptemperatur ist
nicht verfügbar. Sie heißen *Startschwelle Eco+*, *Startschwelle Eco* und
*Startschwelle Komfort*; der Sensor der Stufe `off` ist *Sollwert Stufe
Aus*, der für diese Stufe
eingestellte Wert (0 °C bei einer Wärmepumpe WLW176i). Bei dieser Wärmepumpe
ist die Starttemperatur Eco+ die niedrigste (40 °C), Eco und Komfort folgen
(51 °C und 53 °C). Home Assistant lässt das „+“ weg, wenn es eine Entity-ID
bildet, die Starttemperaturen Eco+ und Eco bekommen daher dieselbe
Basis-ID: Eine endet auf `…_eco_start_temperature`, die andere auf
`…_eco_start_temperature_2`. Auf dieser Installation ist die erste Eco+ und
die zweite Eco. Die Namen zeigen immer die richtige Stufe; im Zweifel endet
die eindeutige ID auf `temperatureLevels:eco` (Eco+) oder
`temperatureLevels:low` (Eco).

Die Warmwasserentität hat eine Temperatursteuerung, die die
gerade aktive Stufe ändert (Komfort, Eco oder Eco+ je nach Betriebsart, die
Stufe des aktuellen Schaltpunkts, Komfort bei einem Kombikessel), und bietet
keine an, solange Warmwasser aus ist; die angezeigte Temperatur bleibt der
gemeldete aktuelle Sollwert (siehe
[PointT-Warmwasser](pointt-hot-water.md#temperaturregler)).

## Wärmeerzeuger

<a id="heat-sources"></a>

Die Kernzähler und -informationen werden für jeden verfügbaren
Wärmeerzeuger angelegt. Optionale Werte entfallen, wenn der zugehörige
PointT-Pfad nicht verfügbar ist oder sein Live-Schema nicht zum
dokumentierten Typ und zur dokumentierten Einheit passt.

| Entität | HA-Typ | PointT-Ressource / Teilwert | PointT meldet beschreibbar | In HA steuerbar | Abfrage |
|---|---|---|:---:|:---:|---:|
| Wärmepumpentyp | Diagnosesensor; Zustände `air_water`, `brine_water` (eine Flüssigkeitsquelle), `exhaust_air_water` und `water_water`, die Namen des Attributs `heat_pump_type` des Wärmeerzeuger-Sensors | `/heatSources/{hs}/heatPumpType` | Nein | Nein | nur beim Start |
| Aktuelle Leistung | Sensor | `/heatSources/{hs}/actualPower` | Nein | Nein | 60 s |
| Aktuelle Leistung in Prozent | Sensor | `/heatSources/{hs}/powerPercentage` | Nein | Nein | 60 s |
| Abtauvorgang | Binärsensor oder Statussensor | `/heatSources/{hs}/defrostActive` | Nein | Nein | 60 s |
| Sole-Eintrittstemperatur | Sensor | `/heatSources/{hs}/brineCircuit/collectorInflowTemp` | Nein | Nein | 60 s |
| Sole-Austrittstemperatur | Sensor | `/heatSources/{hs}/brineCircuit/collectorOutflowTemp` | Nein | Nein | 60 s |
| Anzahl der Starts Gesamt | Diagnosesensor | `/heatSources/{hs}/numberOfStarts` → `total` | Nein | Nein | 15 min |
| Anzahl der Starts Heizung | Diagnosesensor | `/heatSources/{hs}/numberOfStarts` → `ch` | Nein | Nein | 15 min |
| Anzahl der Starts Kühlung | Diagnosesensor | `/heatSources/{hs}/numberOfStarts` → `cooling` | Nein | Nein | 15 min |
| Anzahl der Starts Warmwasser | Diagnosesensor | `/heatSources/{hs}/numberOfStarts` → `dhw` | Nein | Nein | 15 min |
| Anzahl der Starts Poolheizung | Diagnosesensor | `/heatSources/{hs}/numberOfStarts` → `pool` | Nein | Nein | 15 min |
| Austrittstemperatur Kondensator (TC3) | Diagnosesensor | `/heatSources/{hs}/supplyFlowCondenserTemp` | Nein | Nein | 60 s |
| Kompressor-Istdrehzahl (K30/K40 in der Cloud; deaktiviert; in der gemeldeten Einheit, % oder Hz; mit einem lokalen Zugang bleibt die bestehende lokale Entität, wie bei TC1) | Diagnosesensor | `/heatSources/{hs}/refrigerant/compressorActualSpeed` | Nein | Nein | 60 s |
| Kältekreis-Status (K30/K40 in der Cloud; deaktiviert; Zustände wie Heizen, Abtauen oder Warmwasser; mit einem lokalen Zugang bleibt die bestehende lokale Entität, wie bei TC1) | Diagnosesensor, Zustand | `/heatSources/{hs}/refrigerant/status` | Nein | Nein | 60 s |
| Wärmeerzeugertyp | Diagnosesensor; auch `/heatSources/type` eines Raumreglers, dessen `Hybrid_Gas`, `Hybrid_Oil` und `No_Applicance` als `hybrid_gas`, `hybrid_oil` und `no_appliance` erscheinen | `/heatSources/{hs}/type` | Nein | Nein | nur beim Start |
| Betriebszeit Gesamt | Diagnosesensor | `/heatSources/{hs}/workingTime` → `total` | Nein | Nein | 15 min |
| Betriebszeit Heizung | Diagnosesensor | `/heatSources/{hs}/workingTime` → `ch` | Nein | Nein | 15 min |
| Betriebszeit Kühlung | Diagnosesensor | `/heatSources/{hs}/workingTime` → `cooling` | Nein | Nein | 15 min |
| Betriebszeit Warmwasser | Diagnosesensor | `/heatSources/{hs}/workingTime` → `dhw` | Nein | Nein | 15 min |
| Wärmeerzeuger-Info (Einträge) (deaktiviert) | Diagnosesensor; nur die Anzahl der Einträge der Liste, kein Inhalt und keine Attribute; ein Wärmeerzeuger außer dem ersten hängt seine Nummer an | `/heatSources/{hs}/info` | Nein | Nein | 15 min; 30 min mit cloudschonendem Profil |
| Verzögerungszeiten Wärmeerzeuger (Einträge) (deaktiviert) | Diagnosesensor; nur die Anzahl der Einträge der Liste, kein Inhalt und keine Attribute | `/heatSources/delayTimer` | Nein | Nein | 15 min; 30 min mit cloudschonendem Profil |

Startzähler-Entitäten werden auch dann registriert, wenn die erkannte
Ressource beim Start leere oder unvollständige Daten liefert. Die Starts der
Poolheizung werden immer angelegt, aber standardmäßig deaktiviert, weil nicht
jede Anlage einen Pool heizt; aktiviere sie, wenn deine es tut. Auch
andere Teile, die in dem Wert fehlen, aus dem sie zuerst angelegt werden,
etwa Kühlstarts bei einem Gaskessel, werden deaktiviert angelegt; bestehende
Entitäten behalten ihre Einstellung. Sie heißen auf Deutsch *Anzahl der
Starts Poolheizung* und auf Englisch *Number of starts Pool heating*. Du
findest sie unter Einstellungen → Geräte & Dienste → Entitäten, gefiltert
nach dieser Integration. Der Wert bleibt unbekannt, bis das Gateway `pool`
liefert. Er nutzt die bestehende 15-Minuten-Anfrage, ohne zusätzliche
Abfrage.

Die Starts gesamt und die Betriebszeit Wärmeerzeuger gesamt über alle
Wärmeerzeuger (`/heatSources/numberOfStarts`,
`/heatSources/workingTime/totalSystem`) werden deaktiviert angelegt, wenn
die Anlage genau einen Wärmeerzeuger meldet: Sie zeigen dann dieselben Werte
wie dessen Starts gesamt und Betriebszeit gesamt. Bei einer Wärmepumpe ist
die Betriebszeit gesamt die Laufzeit des Verdichters (in der App „Compressor
operating hours total“). Bei einer Kaskade oder einer Hybridanlage
bleiben sie aktiviert. Bestehende Entitäten behalten ihre Einstellung.

Die Sole-Namen folgen den Apps: `collectorInflowTemp` ist die Sole, die vom
Erdkollektor in die Wärmepumpe zurückkommt (Sole-Eintritt, beim Heizen die
wärmere), während `collectorOutflowTemp` die Sole ist, die die Wärmepumpe
zum Kollektor verlässt (Sole-Austritt).
Pfade je Wärmeerzeuger werden nur für IDs abgefragt, die tatsächlich unter
`/heatSources` gemeldet werden.

Was die Einträge von `/heatSources/{hs}/info` und `/heatSources/delayTimer`
bedeuten, ist noch nicht bekannt. Ihre Sensoren zeigen deshalb nur, wie viele
Einträge die Liste hat; die [Diagnosedaten](diagnostics.de.md) ergänzen die
Feldnamen der Einträge und wie viele Einträge welcher Art es gibt, nie einen
Wert. Keine der beiden Listen wird zu einer generischen Entität.

## Werte, die nur der lokale Zugang liefert

<a id="readings-only-the-local-access-provides"></a>

Jeder Wert, den der lokale Zugang anbietet, wird zu einer Entität. Werte, die
im Alltagsbetrieb nicht gebraucht werden, sind nur standardmäßig deaktiviert,
nie weggelassen: Andere Anlagen können Werte melden, wo die bestätigte
Installation keine zeigt. Kennungen, Adressen, Netzwerk- und Datenschutzdaten
werden nie zu Entitäten, ebenso wenig Strukturen ohne einzelnen Wert, die
andere Funktionen speisen (zum Beispiel die Zonenkonfiguration oder die
Gerätelisten).

Signale des Reglers (`/signals/…`) beantwortet das Gateway etwa zehnmal so
langsam wie andere Werte. Die meisten werden jede Minute gelesen: jeder
Zustand, der ein kurzes Ereignis zeigen kann (Kompressor, Abtauen, Ventile,
Heizstäbe, Pumpen und Relais, Warmwasser-Vorgänge, Sperren, Alarme, der
Smart-Grid-Modus, Kühlung aktiv), und jeder Messwert. Signale, die kein kurzes
Ereignis zeigen können, werden seltener gelesen, für jeden Heizkreis,
Warmwasserkreis und jede Wärmepumpe gleich: Uhren ohne eigene Aussage und feste
Verdrahtung (`SRC.RelativeTime`, `SC.RTC.RelativeTimer`,
`SRC.CUHP.PC0ConnectedToLIN` bis `PC2ConnectedToLIN`,
`GWEEBUS.CommissioningStatus`) stündlich; die Urlaubszustände
(`SC.HolidayNew.1.State` bis `8`, `SC.HC1.HolidayMode`,
`SC.DHW1.HolidayModeNew`, `SC.DHW1.HolidayAutoTD`), Soll- und Grenzwerte
(`SC.HC1.FlowTempSetp`, `SC.HC1.MaxFlowTempSetp`,
`SC.HC1.RTSD.CurrentRoomTempSetp`, `SRC.HC1.FlowCtrl.ReqFlowTemp`, die
Vorlaufsollwerte des Energiemanagements, der minimale Kühl-Vorlaufsollwert),
die gedämpfte Außentemperatur, die Laufzeit- und Startzähler
(`SRC.CUHP.Stats.ControlUnit`, `SRC.CUHP.HP1.Stats.…`), Saison- und
Flüstermodus, `SC.HC1.FPD.Active`, `SC.HC1.RTSD.PreventionEcoModeActive`,
der EEBus-Status und die Kompressor-Starttemperatur alle 5 Minuten. Ein für den
lokalen Zugang eingestelltes längeres Intervall gilt auch für sie, und ein
Signal, dessen Entitäten alle deaktiviert sind, wird stündlich gelesen, außer
Zählern, Laufzeiten und Störungen. Ein Zähler verpasst nichts; sein Verlauf bekommt nur weniger Punkte. Nach einer
Änderung des Sollwerts kann *Vorlauf über Sollwert (berechnet)* bis zu
5 Minuten den vorherigen Sollwert verwenden.

Mit einem lokalen Zugang gibt es auf vielen Anlagen einige Werte nur lokal:
Die Cloud bietet sie nicht an, der lokale Zugang liest sie mit seinem
Abfrageplan aber ohnehin, sie verursachen also keine zusätzlichen Anfragen.
Sie werden zu eigenen Sensoren, aber nur für Pfade, die der lokale Zugang
dieser Anlage tatsächlich lesen konnte, und nur, wenn die Cloud für denselben
Pfad keine Ressource anbietet. Ohne aktuellen lokalen Wert bleiben sie nicht
verfügbar; es gibt keinen Cloud-Wert als Rückfall. Dabei behalten sie Einheit
und Geräteklasse ihres letzten Werts (nach einem Neustart die mit ihrer
Entität gespeicherten), ein Stoppen von Home Assistant oder eine Pause des
lokalen Zugangs ändert also weder ihre Einträge in der Entitätsregistrierung
noch ihre Anzeigegenauigkeit. Nach einem Start wird ein lokaler Sensor
verfügbar, sobald sein Wert einmal gelesen wurde; der lokale Zugang liest
eine Ressource nach der anderen und wartet nach einer Zeitüberschreitung eine
Minute, bevor er weiterliest, das kann also einige Minuten dauern. Ein
Gerätezustand wie ein offener Fühler oder zu wenig Durchfluss wird als
unbekannt angezeigt, nie als Zahl. Ein Wert, den der lokale Zugang als Zahl
meldet, wird deshalb angeboten, auch solange er eine Fehlermarke meldet; sein
Wert ist dann unbekannt. Mit und ohne Cloud gelten dieselben Regeln. Die
Einstellung **Lokale Werte für vorhandene Entitäten** wirkt sich nicht auf sie
aus. Bietet die Cloud denselben Pfad später an (zum Beispiel nach einer neuen
Erkennung oder wenn die Kinder eines verweigerten Verzeichnisses direkt
gelesen werden), bleibt ein Sensor mit geprüftem Namen und geprüften
Zuständen (zum Beispiel die Kompressordrehzahl oder der Status des
Kältekreises), wie er ist: Seine eindeutige ID, Entity-ID, sein Name, seine
Zustände, Statistik und Einstellungen ändern sich nicht, und für diesen Pfad
kommt kein Cloud-Sensor hinzu. Der Wert der Cloud wird seine zweite Quelle:
Bei einem Wert, den beide Zugänge gleich melden, entscheidet die Einstellung
**Lokale Werte für vorhandene Entitäten** wie bei jedem solchen Wert (ist sie
aus, wird der Cloud-Wert angezeigt, der lokale, solange es keinen aktuellen
Cloud-Wert gibt); jeder andere Wert zeigt zuerst seinen lokalen Wert und den
der Cloud nur, solange es keinen gibt. Das Attribut `source` nennt den
angezeigten Zugang. Solange ein lokaler Zugang eingerichtet ist, landet ein
geprüfter Wert bei seiner rein lokalen Entität, gleich, was zuerst
eingerichtet wurde: Ein für den Eintrag neuer Wert bekommt sie, solange der
lokale Zugang eingeschaltet ist. Eine Cloud-Entität, die ein solcher Wert
bereits hat, wird nie entfernt, solange sie in Gebrauch ist (aktiviert, von
dir ausgeschaltet oder mit deinem Namen, Symbol, Bereich oder deinen Labels).
Beim nächsten Start läuft sie als rein lokale Entität weiter, mit ihrer
Entity-ID (auch einer von dir geänderten), ihren Einstellungen und ihrer
Statistik, sodass Automationen, Skripte und Dashboards weiter funktionieren;
Name, Kategorie und Zustände werden die geprüften, und eine Reparaturmeldung
nennt sie. Das setzt dieselbe native Einheit voraus, dieselbe
Zustandsklasse, falls sie eine hatte, und eine rein lokale Entität, die jetzt
hinzugefügt werden kann (ein aktueller lokaler Wert oder ein Wert mit fester
Form); sonst bleibt die Cloud-Entität, wie sie ist. Eine Cloud-Entität, die
die Integration deaktiviert angelegt hat, wird stattdessen entfernt, und die
rein lokale Entität kommt hinzu. Hat eine frühere Version eine rein lokale
Entität entfernt, kehrt sie mit ihrer Entity-ID und ihren Einstellungen
zurück, außer eine Cloud-Entität desselben Werts ist in Gebrauch (die läuft
dann weiter, wie oben). Eine, die eine frühere Version an den Sensor der Cloud
übergeben hat, behält ihre Entity-ID und Einstellungen und bekommt wieder
ihren geprüften Namen und ihre geprüften Zustände (mit derselben nativen
Einheit und Zustandsklasse; sonst bleibt sie die der Cloud). Neben einer
registrierten rein lokalen Entität wird auch eine Cloud-Entität desselben
Werts, die in Gebrauch ist, nicht entfernt: Sie wird nicht mehr
bereitgestellt, und eine Reparaturmeldung nennt sie zusammen mit der
Entität, die den Wert jetzt zeigt. Bei anderen rein lokalen Sensoren
übernimmt die Cloud-Entität. Wenn die Sensoren der Cloud eingerichtet werden
(bei einem Start, einem Neuladen oder wenn eine Anlage ihrer Cloud
beitritt), läuft die rein lokale Entität, bevor einer von ihnen hinzukommt,
als Sensor der Cloud weiter, mit ihrer Entity-ID, ihrem Namen, Bereich,
aufgezeichneten Zuständen und ihrer Statistik, wenn es für diesen Pfad genau
einen Cloud-Sensor gibt, er noch nicht registriert ist, die native Einheit
des letzten lokalen Werts der der Cloud entspricht (eine in Home Assistant
gewählte Anzeigeeinheit spielt keine Rolle), die Zustandsklasse gleich bleibt
oder die rein lokale Entität keine hatte und die rein lokale Entität nicht
von der Integration deaktiviert wurde. Eine rein lokale Entität, die nie
einen Wert gezeigt hat, wird nicht fortgesetzt. Sonst, und für einen Pfad,
den die Cloud anbietet, während Home Assistant läuft (dort gelten dieselben
Regeln), wird eine rein lokale Entität, die die Integration deaktiviert und
niemand geändert hat, wie bisher entfernt. Eine Entität in Gebrauch
(aktiviert, von dir deaktiviert oder ausgeblendet, umbenannt oder sonst
angepasst, oder von einer Automation oder einem Skript verwendet) bleibt und
zeigt den Wert weiter, jetzt aus der Cloud. Nur wenn ihre Einheit oder
Zustandsklasse nicht zum Sensor der Cloud passt, kommt dieser sofort mit
eigener Entity-ID hinzu, und die alte Entität bleibt nicht verfügbar, bis du
sie in der Reparaturmeldung entfernst (zweite Liste). Für diesen Vergleich
behält ein rein lokaler Sensor die native Einheit seines letzten Werts in
seinen Entitätseinstellungen; der Eintrag verwirft sie, wenn der Sensor der
Cloud ihn fortsetzt.

<a id="entities-without-a-source"></a>
Nachdem der lokale Zugang entfernt wurde, bleiben die rein lokalen Entitäten
registriert; die, die kein anderer Zugang der Anlage liefert, sind nicht
verfügbar. Sie werden nie automatisch entfernt, ebenso wenig das
Installationsdatum und die sechs Auslastungssensoren des lokalen Zugangs.
Entitäten, die die Integration deaktiviert hat, die niemand geändert hat und
die kein eingerichteter Zugang der Anlage mehr liefern könnte (ein- oder
ausgeschaltet), stehen in der Reparaturmeldung **Entitäten ohne Quelle können
entfernt werden**, sobald zwei Prüfungen im Abstand von mindestens 24 Stunden
sie gefunden haben (bei einem Start und einmal am Tag, nur solange die Anlage
normal läuft); entfernt werden sie erst, wenn du es dort bestätigst.
Aktive Entitäten ohne Quelle, die niemand angepasst hat (kein Name, Symbol,
Bereich, Label) und die keine Automation, kein Skript, keine Szene und keine
Gruppe nutzt, stehen dort ebenfalls, in einer dritten Liste, in der nichts
angehakt ist: Ob ein Dashboard, eine Vorlage oder ein Helfer sie nutzt, kann
Home Assistant nicht prüfen; hake eine nur an, wenn nichts davon sie nutzt.
Entitäten, die du geändert hast (umbenannt, mit Symbol, Bereich oder Label,
deaktiviert oder ausgeblendet), die ein Gerät deaktiviert hat oder die eine
Automation, ein Skript, eine Szene oder eine Gruppe nutzt, stehen nicht darin; deaktivieren oder ausblenden geht, und mit dem lokalen
Zugang zeigen sie wieder Werte. Home
Assistant behält einen entfernten Eintrag, solange der Eintrag der Integration
besteht (und 30 Tage, nachdem dieser entfernt wurde): Wird der Zugang wieder
hinzugefügt, kommt die Entität mit ihrer Entity-ID und ihren Einstellungen
zurück. Sie gehören zum Cloud-Zugang der Anlage: Solange dieser Zugang
gestoppt ist (zum Beispiel beim Warten auf eine neue Anmeldung), werden sie
ebenfalls nicht bereitgestellt, außer solange die Entitäten der Anlage aus
dem gespeicherten Bestand oder allein aus ihren lokalen Werten kommen (siehe
[wenn die Cloud stoppt](source-selection.de.md#wenn-die-cloud-stoppt)).

| Aktiviert | Werte |
| --- | --- |
| ja | aktueller Vorlauf-Sollwert, Primärvolumenstrom (L/h), Kompressor- und Heizstableistung (W), Status des Kältekreises, Heizkreispumpe, laufende thermische Desinfektion, Silent-Modus, EVU-Sperre, Drehzahl (%) von Ventilator der Außeneinheit (PL3) und primärer Heizungspumpe (PC0), Vorlauftemperatur primär (TC1), Luftansaugtemperatur (TL2), Temperaturen von Heißgas (TR6), Flüssigkeitsleitung Heizen (TR3), Hochdruck (JR1), Niederdruck (JR0) und Saugleitung (TR5) |
| nein | Speichertemperatur (derselbe Wert wie die Warmwassertemperatur), Temperaturen von Flüssigkeitsleitung Kühlen (TR4) und Kompressor; Kompressordrehzahl (%, praktisch derselbe Wert wie die aktivierte Kompressormodulation); ein zweiter Wert der Kompressorleistung und eine grobe Heizstableistung; Lüftungswerte: Fortluft-, Abluft-, Außenluft- und Zulufttemperatur, Feuchte innen, außen und höchste (%), Luftqualität innen, außen und höchste (ppm, keine Geräteklasse), Leistung von Fortluft- und Zuluftventilator, Sommer-Bypassklappe und Leistung des Zusatzheizregisters (%), Drehzahl des Fortluftventilators (U/min), Drehzahl des Zuluftventilators (keine Geräteklasse oder Statistik), Laufzeit (min, mit Langzeitstatistik) und Filterrestzeit (min, keine Statistik) und die Fortluftventilatorstufe; welche Teile eine Leistungsbegrenzung betrifft (`/system/powerConstraints/affectedDomain/…`): der Zuheizer für Heizen, für den Warmwasserspeicher und für den Primärkreis sowie der Kältekreis, auch Heizen, Kühlen, Warmwasser und Pool, jeweils ein Zustand (elektrische Leistungsbegrenzung, Leistungswächter, Lastspitzenkappung; jeder andere Zustand, den der Regler meldet, wird wie gemeldet angezeigt, Wörter in Binnenmajuskelschreibung mit `_` verbunden). Die Bedeutung der Zustände ist erwartet, an einer echten Installation ungetestet. Außerdem jeder andere Zustand einer Leistungsbeschränkung, den der Regler meldet (`/system/powerConstraints/…/status`): Warmwasserabsenkung bei Störung, die Sperren von Zuheizer, Kühlen, Warmwasser und Heizen, die Leistungsgrenze und der PV-Eingang der externen Eingänge, die Abschaltungen wegen Quelltemperatur für Heizen und Kühlen (zu hoch, zu niedrig), Wartungsbetrieb, elektrisches Leistungsziel, elektrische Leistungsbegrenzung, Leistungswächter und die Sperre des Zuheizers durch den Benutzer, jeweils aktiv oder inaktiv (erwartet, an einer echten Installation ungetestet) |
| nein, Diagnose | die anderen internen Signale des Reglers (`/signals/…`) mit Zahlenwerten: Einheit aus dem Wert übernommen, Langzeitstatistik, wenn diese Einheit die einer Messgröße ist (nicht für Lauf- und Restzeiten), Bedeutung nicht im Detail dokumentiert. Ein Wert, der als freier Text kommt (ein Signal oder ein dokumentierter Wert ohne erklärte Werte), ist ein Textsensor und wird wie gemeldet angezeigt (höchstens 255 Zeichen, ein Zeilenumbruch oder Tabulator als Leerzeichen, Steuerzeichen entfernt). Kennungen, Adressen, Schlüssel (zum Beispiel die Verknüpfungs-ID des Energiemanagements), Namen und Netzwerkdaten werden nie angeboten; bei einem Text auch in jeder anderen Schreibweise (klein, zusammengesetzt oder im Plural), wie in der Cloud. |

Die aktivierten Werte ergeben, was eine hydraulische Ansicht der Wärmepumpe
zeigt: ihr Vorlauf (TC1) und Rücklauf, die Quellenluft (TL2), die Drehzahlen
von Ventilator und Pumpen und der Kältekreis. Nach einem Update von 0.8.x
werden sie beim nächsten Start aktiviert, außer du hast sie selbst deaktiviert.
Ihre Entity-IDs bleiben, wie sie waren; TC1 und TL2 behalten die IDs ihrer
früheren Namen, zum Beispiel `…_additional_heater_flow_temperature` und
`…_evaporator_temperature`.

Die Signale des Reglers werden so angeboten: Signale, die als wahr oder
falsch gemeldet werden, auch als deklarierte Zustände TRUE/FALSE, sind
An/Aus-Zustände (`on`/`off`, nicht `true`/`false`);
Kompressor, Heizstabstufen 1 bis 3, Kondensatwannen- und
Kurbelgehäuseheizung, primäre Heizungspumpe (PC0), Kühlung, Silent-Modus
(Signal), zu geringer Heizvolumenstrom und ein überhitzter Inverter sind
aktiviert. Das Warmwasser-3-Wege-Ventil (VW1) und das 4-Wege-Ventil (VR4)
sind ebenfalls aktiviert und zeigen die Stellung statt an/aus: VW1 *Heizung*
oder *Warmwasser*, VR4 *Heizen* oder *Kühlen/Abtauen*. An einer echten
Wärmepumpe (sie kühlt nicht) passte das zum aufgezeichneten Verlauf mehrerer
Tage: VR4 war bei jedem Abtauen an, auch bei einem Abtauen während einer
Warmwasserladung, und sonst aus; VW1 war bei jeder Warmwasserladung an und in
den letzten ein bis drei Minuten jedes Abtauens, wenn die Wärmepumpe auch der
Warmwasserseite Wärme entnimmt. Die An-Zustände anderer Außeneinheiten sind
nicht bestätigt. Ein zweiter Kompressorstatus, die Heizstabstufe 4 und die
Heizkreispumpe (PC1) von Heizkreis 1 sind deaktiviert. Die
Warmwasser-Aufheizung (`SRC.IntDHW.HeatUpActive`) ist ein
An/Aus-Zustand, deaktiviert: Der Regler deklariert sie als aus, heizen und
nachheizen, und sowohl heizen als auch nachheizen zeigen *Ein*. An einer
echten Wärmepumpe war sie bei jeder Warmwasserladung an und aus, während die
Wärmepumpe abtaute; Nachheizen wurde nicht gesehen. Signale, die benannte
Zustände ohne Einheit deklarieren, sind Zustände; der aktuelle Heiz-/Kühlstatus
(Signal), der Heiz-/Kühlzustand und der Smart-Grid-Modus sind aktiviert, die
Urlaubsplätze und andere Zustände deaktiviert. Ein Signal mit Einheit bleibt
eine Zahl: Seine benannten Markierungszustände (zum Beispiel ein offener
Fühler) zeigen keinen Wert. Gedämpfte Außentemperatur,
Kondensatwannentemperatur (TA4), Heizleistung (thermisch), die Öffnung des
Expansionsventils VR1 und des Sammlerventils VR0 (%), die Kompressorlaufzeiten
für Heizen, Warmwasser und Kühlen (in Stunden angezeigt) und der Volumenstrom
(PC1) von Heizkreis 1 sind aktiviert. Die Kompressorlaufzeiten haben
eine Langzeitstatistik als wachsende Summe, wie die Betriebszeiten der Cloud;
nach einem Update von 0.8.x beginnt die Statistik mit dem Update, frühere
Werte bleiben nur im Verlauf.
Die Einschaltverzögerung des Kompressors ist deaktiviert. Elf Signale, die
eine zweite Quelle eines Werts sind, den schon eine andere Entität zeigt,
sind nach dieser mit „(Signal)“ benannt, zum Beispiel
*Kompressor-Istdrehzahl (Signal)*, *Rücklauf zur Wärmepumpe (TC0, Signal)*
oder *Speichertemperatur (TW1, Signal)* und *Außentemperatur
(Signal)*; sie sind deaktivierte Diagnose-Entitäten mit Langzeitstatistik,
wo ihre Einheit die einer Messgröße ist. Das Relais des
Warmwasser-3-Wege-Ventils zeigt die Ventilstellung wie VW1 (*Heizung* oder
*Warmwasser*). Ein Sensor *Installationsdatum* wird aus den drei Signalen des
Installationsdatums abgeleitet (Jahr gezählt ab 2000); die Teile bleiben
verfügbar, deaktiviert. Ein Datum in der Zukunft oder eines, das es nicht
gibt (das Platzhalterjahr 60 eines Reglers, dem nie ein Datum gegeben wurde,
ist 2060), wird als unbekannt angezeigt. Externe Eingänge und die
Zuordnung des Raumreglers sind deaktivierte Zustände.

Ein Signal, das in einer Druckeinheit gemeldet wird (`mbar`, `hPa`, `kPa`
oder `Pa`, zum Beispiel eine Druckdifferenz), zeigt seinen Wert mit
dieser Einheit als Druck an, wie eines in `bar`. Der Wert wird wie gemeldet
angezeigt und nie umgerechnet; eine andere Schreibweise zeigt die Zahl
weiterhin ohne Einheit. Das ist nur mit synthetischen Antworten getestet und
an einer echten Anlage nicht geprüft.

Drei Gateway-Zustände haben Texte in jeder Sprache: der EEBus-Status
(`GWEEBUS.Status`), die EEBus-Inbetriebnahme
(`GWEEBUS.CommissioningStatus`) und die Inbetriebnahmeprüfung der
Wärmepumpe (`SRC.CUHP.StartUpCheck`), mit den Zuständen, die das
Referenz-Gateway deklariert (zum Beispiel *Nicht in Betrieb genommen*,
*Keine EEBus-Verbindung (kein vertrauenswürdiger Partner)* oder *Läuft*). Nur
die angezeigten Texte ändern sich: Name, eindeutige ID, Entity-ID,
Standardaktivierung und aufgezeichnete Zustände bleiben, wie sie waren. Ein
Zustand, den das Gateway zusätzlich deklariert, wird so angezeigt, wie das
Gateway ihn meldet.

An/Aus-Signale sind Enum-Sensoren (`sensor.…` mit den Zuständen `on` und
`off`), keine Binärsensoren. Automationen, Vorlagen oder Karten, die für einen
`binary_sensor.…` eines solchen Signals geschrieben wurden, brauchen die
Entity-ID des Sensors und die Zustände `on`/`off`. Ein Signal, das das
Gateway nicht mehr aufführt, behält seine Entität: Sie wird nicht verfügbar,
und die Integration löscht sie nicht, damit Verlauf und Einstellungen für den
Fall erhalten bleiben, dass das Gateway das Signal wieder aufführt.

Einen Volumenstrom, der für seinen Sensor zu gering zum Messen ist, meldet das
Gerät als seinen deklarierten Zustand für geringen Durchfluss (zum Beispiel
`lowflow` mit dem Wert 65535). Der Volumenstrom der Wärmepumpe und der von
Heizkreis 1 zeigen dann „unbekannt“ mit den Attributen
`measuring_range: below` (angezeigt als „Unter Messbereich“) und
`reported_state: low_flow` (der Zustand, den das Gerät statt eines Werts
gemeldet hat), damit sich ein solcher Durchfluss von einem fehlenden Wert
unterscheiden lässt; ein gemessener Durchfluss hat kein solches Attribut, und
ein gemessener Wert 0 bleibt 0. Ein über den Cloud-Zugang gelesener
Volumenstrom wird genauso behandelt, wenn sein Wert den Zustand für geringen
Durchfluss deklariert: „unbekannt“ statt 65535, mit denselben Attributen.

Ein Sollwert, den der Regler als seinen deklarierten Aus-Wert meldet (ein
Eintrag `off` in seiner Zustandsliste), zeigt „unbekannt“ mit
dem Attribut `reported_state: off` statt des Werts, bei Sensoren und Zahlen
gleichermaßen; siehe
[Heizungsbedienung](heating-controls.md#ein-als-aus-gemeldeter-sollwert).

Zwei Diagnose-Binärsensoren zeigen dasselbe als an/aus, damit
sich die Zeit unter dem Messbereich aufzeichnen lässt: **Primärdurchfluss
unter Messbereich** folgt dem Durchfluss des Wärmeerzeugers
(`/heatSources/hs1/pumpVolumeFlow`, sonst dem Signal
`SRC.SystemPumpVolumeFlow`), und **Heizkreis 1 – Durchfluss unter
Messbereich (PC1)** folgt `SRC.HC1.FlowCtrl.PumpVolumeFlow`. Sie sind an,
solange der Zustand für geringen Durchfluss gemeldet wird, aus, solange ein
Wert gemessen wird, und nicht verfügbar ohne aktuellen Wert oder bei einem
anderen Gerätezustand (zum Beispiel einem offenen Fühler). Es gibt sie nur,
wo der Durchflusswert an der Anlage existiert (eine Sole/Wasser-Wärmepumpe
ohne Wert für den Primärdurchfluss bekommt keinen primären), sie sind
standardmäßig deaktiviert und senden keine eigene Anfrage.

Die beiden Sollwerte, die der Regler für einen Energiemanager hält
(`SRC.CUHP.EM.UsedLowerFlowTempSetp` und `SRC.CUHP.EM.UsedUpperFlowTempSetp`),
zeigen den Wert, den der Regler meldet, 0 eingeschlossen, auch solange der
Energiemanagement-Status „nicht verbunden“ meldet. An einer echten
Installation ohne Energiemanager melden beide ständig 0, was sehr
wahrscheinlich bedeutet, dass kein Energiemanager eine Vorlauftemperatur
anfordert.

Wenn eine bestehende Entität eines Signals ihre geprüfte Form bekommt,
behält sie ihre eindeutige ID und Entity-ID; ihre Geräteklasse, Einheit oder
Zustandsklasse kann sich ändern. Eine Laufzeit, die in Sekunden angezeigt
wurde, behält diese Einheit (wähle bei Bedarf Stunden in den
Entitätseinstellungen); neue beginnen in Stunden.

Das Signal *Heizleistung (thermisch)* („Heat output (thermal)“) passt zum
Wärmemengenzähler, es ist also die thermische Heizleistung, nicht die
elektrische Leistung.

Die Namen folgen dem Wortlaut des Info-Menüs des Reglers (MX400); ein selbst
gesetzter Name bleibt:

- Deutsch: *Kompressor* statt *Verdichter* in jedem Namen, wie am Regler (zum
  Beispiel *Kompressorlaufzeit Heizen*).
- Englisch: *Drip pan temperature (TA4)*, wie der *Drip pan heater (EA0)*;
  das *4-way valve* des Hybridmanagers.
- *Primary flow rate (PC0)* / *Volumenstrom primär (PC0)* für den Durchfluss
  des Wärmeerzeugers (`…/pumpVolumeFlow`), den seine zweite Quelle
  *Volumenstrom primär (PC0, Signal)* wiederholt.
- Das Saisonsignal `SC.SeasonOpt.Mode` ist *Aktueller Heiz-/Kühlstatus
  (Signal)*: Es wiederholt den aktuellen Heiz-/Kühlstatus der Cloud.
- Die Signale für Warmwasser-Aufheizung, Speichertemperatur und
  Außentemperatur haben Namen statt *Signal SRC.…*.

Die Signale von Heizkreis 1 werden in der Gruppe des Kreises benannt, wie seine
anderen Entitäten: *Heizkreis 1 – Volumenstrom (PC1)* (englisch *Heating
circuit 1 – Flow rate (PC1)*), und ebenso für seine Pumpe, Pumpenanforderung,
Pumpendrehzahl, seinen Vorlauf-Sollwert, die angeforderte und maximale
Vorlauftemperatur, den aktuellen Raumsollwert und den Urlaubsmodus. Die
Pumpenbezeichnung (PC1) und der Zusatz *(Signal)* bleiben: Sie unterscheiden
die Pumpe an der Anlage und die zweite Quelle eines Werts. Signale ohne
geprüfte Bedeutung behalten ihren Signalpfad (zum Beispiel *Signal
SC.HC1.FPD.Active*). Die Entity-IDs folgen diesen Namen (siehe [Entity-IDs
folgen den Namen](#entity-ids-follow-the-names)); selbst gesetzte Namen
bleiben.

Dieselben Signale weiterer Kreise und Wärmepumpen (Heizkreise 2 bis 4,
Warmwasserkreis 2, Wärmepumpe 2 und weitere, wie der Regler sie nummeriert)
haben dieselbe Form und Standardaktivierung wie die von Heizkreis 1,
Warmwasserkreis 1 und Wärmepumpe 1 und werden in der Gruppe ihres Kreises
oder Wärmeerzeugers benannt: zum Beispiel *Heizkreis 2 – Vorlauf-Sollwert
(Signal)*, *Warmwasser 2 – Urlaubsmodus* oder *Wärmepumpe 2 –
Kondensatwannentemperatur (TA4)* (die Gruppe von Wärmeerzeuger 2; ein Signal
von Wärmepumpe 2 oder einer weiteren und jeder Wert, den nur der lokale Zugang
für Wärmeerzeuger 2 oder einen weiteren liefert, etwa *Wärmepumpe 2 –
Soledruck*, heißt immer *Wärmepumpe N*, auch bevor der Typ des Wärmeerzeugers
gelesen ist). Die
Pumpennamen eines weiteren Heizkreises haben keine Pumpenbezeichnung
(*Volumenstrom*, *Heizkreispumpe (Relais)*, *Pumpenanforderung*, *Drehzahl
Heizkreispumpe*): PC1 gehört zu Heizkreis 1. Die Signale von Heizkreis 1,
Warmwasserkreis 1 und Wärmepumpe 1 behalten ihre Namen. Bisher waren die
Signale weiterer Kreise und Wärmepumpen deaktivierte Diagnose-Entitäten mit
dem Signalnamen (*Signal SC.HC2.FlowTempSetp*); eine solche vorhandene Entität
behält ihre Entity-ID, und eine, die jetzt standardmäßig aktiviert ist, wird
durch das Update nicht aktiviert.

Heizkreis 1 hat weitere benannte Signale, jeweils auch für die weiteren
Kreise: *Taupunkttemperatur* (der Taupunkt, den der Regler für das Kühlen aus
der Feuchte eines Raumreglers bildet), *Raumtemperatur (zweite
Fernbedienung)*, *Luftfeuchte (zweite Fernbedienung)* und
*Taupunkttemperatur (zweite Fernbedienung)* (eine zweite Raumfernbedienung des
Kreises), *Vorlauftemperatur (Mischermodul)* (TC1 des Mischermoduls des
Kreises), alle aktiviert; *Mischerstellung (Signal)* und
*Pumpenanforderung (Mischermodul)*, deaktivierte Diagnose-Entitäten wie andere
zweite Quellen. *Siphonfüllprogramm aktiv* (ein Gas-Brennwertgerät nach der
Inbetriebnahme oder langem Stillstand) ist ein deaktivierter
Diagnose-Ein/Aus-Zustand. Eine Temperatur, die eine Fehlermarke meldet (zum
Beispiel ohne Feuchtefühler), zeigt unbekannt. Eine vorhandene Entität dieser
Signale behält ihre Aktivierung; das Update aktiviert keine davon. Ihre
Bedeutung folgt den Anleitungen des Herstellers; ich habe sie in Diagnosen
anderer Anlagen gesehen, nicht an meiner eigenen.

Dokumentierte Werte, deren Name bisher aus dem Pfad gebildet wurde, haben
Namen aus der Spezifikation: *Mischerstellung* (aktiviert),
*Lufttemperatur Verdampfer (TL1)*, *Soledruck* (bar), *Volumenstrom Sole*,
*Status Sicherheitsplatine* und *Ersatzbetrieb* (ein Text) sind aktiviert;
*Speichertemperatur oben* und *Rücklauftemperatur Wärmeerzeuger* sind
deaktiviert, weil sie sehr wahrscheinlich die Warmwassertemperatur und die
Rücklauftemperatur des Wärmeerzeugers noch einmal zeigen; *Funkverbindung*,
*Smart Function aktiv* und *Power Guard aktiv* sind aktivierte
Diagnose-Entitäten; *Kältekreise verbunden*, *Funkfehler*, *Funkkopplung*,
*Funksignal (Stufe)*, *Funkverbindung unterbrochen seit* (ein Text),
*Firmwareversion* (ein Text) eines Funkgeräts, *Zuordnung Raumregler (RHC)*
und *Kühlsperre (Eingangsstatus)* sind deaktivierte Diagnose-Entitäten;
*Ventilöffnung* und *Stellantrieb-Leistung* eines Funkventils sind
deaktiviert. Ihre Einheiten sind an einer echten Anlage noch nicht bestätigt:
Ein Wert in einer anderen Einheit, ohne Einheit oder mit einer unbekannten
zeigt wie bisher seine Zahl, ohne Geräteklasse. Ein Wert, den auch die Cloud
anbietet, behält wie bisher die Entität der Cloud und heißt aus der Cloud und
über den lokalen Zugang gleich (*Power Guard* und *Smart Function* bleiben in
jeder Sprache Produktnamen). Vorhandene Entitäten behalten ihre Entity-IDs.

Zwei Werte des Gateways sind deaktivierte Diagnose-Entitäten des lokalen
Zugangs, nur wo das Gateway sie beantwortet: *Fortschritt Datenverarbeitung*
(in Prozent) und *Status Internetzeit* (*Verfügbar* oder *Nicht verfügbar*: ob
das Gateway die Zeit aus dem Internet hat). Die Cloud verweigert den Status der
Internetzeit; wo die Cloud einen der beiden anbietet, bleibt ihre Entität.

Zwei Namen des Kältekreises sagen, was die Sensoren messen, auch
wo der Wortlaut des Reglers abweicht. Das Info-Menü nennt TR3 und TR4
*Verflüssigertemp. Heizung* und *Verflüssigertemp. Kühlung*; die
API-Dokumentation nennt sie Temperaturen der Flüssigkeitsleitung, und das
messen sie auch. Die Verflüssigungstemperatur ist die Hochdrucktemperatur
(JR1), die Verdampfungstemperatur die Niederdrucktemperatur (JR0).

- *Temperatur Flüssigkeitsleitung Heizen (TR3)* / *Liquid line temperature
  heating (TR3)*: das flüssige Kältemittel hinter dem
  wasserseitigen Wärmetauscher beim Heizen. An einer echten Wärmepumpe liegt
  der Wert etwas unter JR1 und der Wassertemperatur am Kondensatoraustritt
  (TC3).
- *Temperatur Flüssigkeitsleitung Kühlen (TR4)* / *Liquid line temperature
  cooling (TR4)*: die Flüssigkeitsleitung des Kühlbetriebs. Beim
  Heizen sitzt der Fühler am Verdampfereintritt; bei einer Wärmepumpe, die
  nicht kühlt, misst er dann etwa die Niederdrucktemperatur (JR0), unter der
  Luftansaugtemperatur (TL2).
- Die Vorlauftemperatur der Anlage, siehe
  [Gateway und Anlage](#gateway-and-system).

Ihre Entity-IDs sind `…_liquid_line_heating` und `…_liquid_line_cooling`;
TR3 ist aktiviert, TR4 deaktiviert.

Weitere Namen, wiederum nur für Entitäten ohne eigenen Namen:

- *Wärmeerzeuger aktiv* / *Heat source active*: Den
  Wert (`flameStatus`) gibt es bei Kesseln und Wärmepumpen, der Name sagt
  daher weder Brenner noch Kompressor.
- *Heiztemperatur* und *Absenktemperatur* für die Sensoren des Heizkreises,
  so wie die Zahlen-Bedienelemente heißen.
- *Heizleistung (thermisch)* / *Heat output (thermal)* und *Sammlerventil
  (VR0)* / *Receiver valve (VR0)* (der Wert ist das Signal
  `ReceiverValveActual`).
- *Flüstermodus* / *Silent mode* ist der eine Begriff für die Einstellung,
  ihren Zustand und das Signal (*Flüstermodus aktiv (Signal)*);
  *Saisonumschaltung* / *Season switching* für die Auswahl und den Sensor.
  Die beiden Kopien des Kompressorzustands heißen *Kompressor läuft
  (Anzeigesignal)* und *Kompressor läuft (Wärmepumpensignal)*.
- *Gateway-ID*, *Softwarefamilie*, *Variabler Tarif – Unterstützung*,
  *iSRC-Installationsstatus* und *Wärmeerzeugertyp* neben *Anlagentyp*.
- Reglersignale, deren Bedeutung aus ihrem Pfad und den aufgezeichneten
  Werten folgt, haben Namen statt *Signal SRC.…*: EEBus-Status und
  EEBus-Inbetriebnahmestatus, die externen Sperren von Zuheizer, Heizen,
  Warmwasser und Kompressor, die maximale Kompressordrehzahl, der Summer, die
  Betriebszeit des Reglers, die Relais des Ventilators und der Gasventile,
  die Kennzeichen für Soletemperatur und Kollektordruckschalter, die
  Kompressorstarts für Kühlen, die maximale Vorlauftemperatur, der aktuelle
  Raumsollwert und der Urlaubsmodus von Heizkreis 1, die Modulation der
  primären Heizungspumpe (PC0) und die acht Urlaubsplätze. Sie bleiben
  allgemeine, deaktivierte Diagnose-Entitäten. Signale, deren Bedeutung offen
  ist, behalten den Signalpfad, zum Beispiel zwei der vier Kennzeichen
  *PermittedAirTemp/Temp*, die für einen Temperaturnamen an/aus melden (die
  anderen beiden haben Namen, siehe unten).

Weitere Reglersignale haben Namen statt *Signal …*, wiederum nur für
Entitäten ohne eigenen Namen. Sie bleiben allgemeine, deaktivierte
Diagnose-Entitäten. Die Namen folgen den Handbüchern des
Herstellers, den Zustandsnamen, die das Gateway deklariert, und den an einer
echten Installation aufgezeichneten Werten; wo nur der Signalname für eine
Bedeutung spricht, sagt der Name nicht mehr als der Signalname.

- Warmwasser: *Warmwasser – Urlaubsmodus* (Zustände *Keiner*, *Automatik
  (AUTO_SAT)*, *Aus*, *Ein – Eco*, *Ein – niedrig*, *Ein – hoch*, so wie das
  Gateway sie nennt; welcher davon welcher Urlaubseinstellung des Reglers
  entspricht, ist nicht geklärt), *Warmwasser – Extra aktiv
  (Sollwertbildung)* und *(Wärmeerzeuger)*, *Warmwasser – Elektroheizstab*,
  *Warmwasser – Zirkulationspumpe*, *Thermische Desinfektion –
  Haltezeit-Timer*.
- Wärmepumpe: *Kompressor – Anlaufsequenz* (etwa eine Minute lang an, direkt
  bevor der Kompressor nach einem Stillstand startet, wie an einer echten
  Installation aufgezeichnet; nicht vor jedem Start), *Kompressor –
  Starttemperatur*, *Entlüftungsprogramm aktiv*, *Heizband*, *Elektrischer
  Zuheizer aktiv (Anzeige)*, *Zuheizer – Alarmeingang*, *Kühlen –
  Mindest-Vorlaufsollwert*, die vier Abschaltungen *Heizen/Kühlen gestoppt:
  Außentemperatur zu hoch/zu niedrig*.
- Pumpen und Regler: *Pumpe PC0/PC1/PC2 am LIN-Bus angeschlossen*,
  *Pumpenanforderung (PC1)* von Heizkreis 1, *Regler – Start-up-Prüfung*,
  *Reglerzeit relativ (Minutenzähler)*.
- *Energiemanagement – unterer/oberer Vorlaufsollwert*.
- *Außentemperatur über/unter zulässigem Bereich (Wärmepumpe)*:
  An/Aus-Kennzeichen für den zulässigen Außenluftbereich der Wärmepumpe. Sie
  und die beiden anderen *Permitted*-Signale (`HighestPermittedTemp`,
  `LowestPermittedFlowTemp`, deren Bedeutung offen ist und die den
  Signalpfad behalten) sind in jeder Form der Antwort An/Aus-Zustände, nie
  eine Temperatur.
- Signale, die an einer Sole/Wasser-Wärmepumpe gesehen wurden:
  *Hochdruckschalter*, *Sammelalarm*, *EVU-Sperre aktiv (Anzeige)*,
  *Kompressor-Sollwert*, *Drehzahl Heizkreispumpe (PC1)* von Heizkreis 1,
  *Volumenstrom Heizungsanlage* und die digitalen Eingänge *externe
  Abschaltung*, *Luftdruckschalter* und *Öltemperatur hoch*. Derselbe Regler
  bedient mehrere Arten von Wärmepumpen, ein Eingang sagt also nichts über
  die Art der Anlage. Die Drehzahl der Solepumpe
  (`brineCircuit/pumpSpeed`) ist *Drehzahl Solepumpe*.

Signale, deren Bedeutung offen ist, behalten den Signalpfad: `G3Relay`,
`IntDHW.DHURunning`, `SC.HC1.FPD.Active`,
`SC.HC1.RTSD.PreventionEcoModeActive`, `SC.DHW1.HolidayAutoTD`,
`SC.RTC.RelativeTimer`, die beiden *Permitted*-Signale oben,
`SRC.AutoFillingActive` und die beiden Signale `TimerStopHeatingSeason`.

Die aktuelle Wärmeanforderung (`/heatSources/actualHeatDemand`) meldet
`frost` neben `ch`, `dhw` und keiner. Sie wird als *Frostbereich*, nicht
als *Frostschutz* angezeigt: An einer echten Installation meldete die
Wärmepumpe im normalen Heizbetrieb `frost`, sobald die Außentemperatur unter
etwa 6,5 °C lag, und `ch` darüber, bei Raum- und Vorlauftemperaturen weit
weg von jedem Frostschutz. In einer längeren Aufzeichnung (Außentemperaturen
von etwa 0 °C bis 13 °C) folgte die Umschaltung enger der
Luftansaugtemperatur (TL2) der Wärmepumpe: `frost` unter etwa 5,5 °C und
`ch` ab etwa 6 °C aufwärts, während der Kältekreis heizte. Während eines
Abtauens ist der Wert etwa eine Minute lang `ch`, dann leer, dann wieder
`ch`. Was der Hersteller damit meint, ist nicht dokumentiert.

Manche Regler deklarieren außerdem `ch_heat`, `ch_cool`, `dhw_exclusive`,
`dhw_nonexclusive` und `pool`. `ch_heat` wird als Heizen angezeigt, die
beiden `dhw_…`-Einträge als Warmwasser; `ch_cool` und `pool` werden wie
gemeldet angezeigt. Ein aktiver Eintrag, den das Gerät nicht deklariert, oder
`ch_cool` oder `pool` zusammen mit einer anderen Anforderung macht den
Zustand unbekannt statt *Keine*; nur eine leere Liste oder ein leerer
Eintrag bedeutet keine Anforderung. Ein Regler, der die Wärmeanforderung als
eine Zahl (einen Prozentwert) meldet, bekommt stattdessen einen Sensor mit
dieser Zahl und ihrer Einheit.

Geprüft am aufgezeichneten Verlauf einer Wärmepumpe (11 Tage mit 14
Abtauungen, 5 Warmwasserladungen und einem Neustart des Reglers): Das Signal
*Elektrischer Zuheizer aktiv (Anzeige)* war genau einmal an, eine Minute lang
am Ende eines Abtauens, zur selben Zeit wie *Zuheizer Stufe 3*, und innerhalb
von zwei Minuten stieg der Energiezähler des elektrischen Zuheizers von 0 auf
0,07 kWh; das bestätigt seinen Namen. Das Signal *Warmwasser –
Elektroheizstab* blieb in dieser Minute und bei jeder Warmwasserladung aus.
Die *Kompressor – Starttemperatur* folgte eng der Außentemperatur (etwa 8 °C
bei 1 °C außen, 18 °C bei 13 °C außen) und fiel beim Neustart des Reglers
auf 0 °C; sie ist ein Wert, der von der Lufttemperatur abhängt, keine
gemessene Temperatur. *Kühlen – Mindest-Vorlaufsollwert* wechselte beim
selben Neustart von 18 °C auf 0 °C und blieb bei 0 °C. Das Signal
`SC.RTC.RelativeTimer` zählt nicht: Es blieb zwischen zwei Neustarts des
Reglers konstant und sprang beim Neustart um 11.400 Minuten. Die übrigen
benannten Signale änderten in diesem Zeitraum ihren Zustand nicht, ihre
Namen stützen sich also auf die Signalnamen, die Handbücher und die
deklarierten Zustände.

Die Softwareversion der Außeneinheit ist der Diagnosesensor
**Außeneinheit – Softwareversion**. Er liest die Modullisten, die die
Integration ohnehin liest (die Systeminformationen der Cloud, die lokalen
Systeminformationen), nimmt nur ein Modul, dessen Rolle `outdoor_unit` ist
(aus der Modelltabelle der Wärmeerzeuger oder aus seiner Typnummer an seinem
Platz, siehe [Modelle der Wärmeerzeuger](#heat-generator-models); es zählt
auch der Produktname einer dokumentierten Außeneinheit (WLW MB AR,
AW OR-S/OR-T, CS3800i AW O-S/O-T, CS8800i AW O-T) in beliebiger
Schreibweise, auch ohne Hardwaretyp), und zeigt seine Version mit seinem
Produktnamen und Hardwaretyp (`null`, wenn das Modul keinen meldet) als
Attributen; Seriennummern werden nie gelesen. Er behält seine letzte Version
über einen Neustart. An einer echten Installation mit einer
Split-Luft/Wasser-Wärmepumpe wurde dort die Version der Außeneinheit
gefunden; kein Reglersignal meldet sie. Ein Sollwert für den Druck der
Heizkreispumpe (PC1) ist über die Schnittstelle nicht verfügbar: Weder die
Reglersignale noch die dokumentierten lokalen oder Cloud-Ressourcen einer
echten Installation melden einen. Weitere Einstellungen, die nur das
Servicemenü bietet, sind unter
[Heizungsbedienung](heating-controls.md#werte-nur-im-servicemenü)
aufgeführt.

Hybridanlagen mit einem Hybridmanager HM200 melden über den lokalen Zugang
zusätzliche Werte der Außeneinheit und des Hybridmanagers: Temperaturen der
Außeneinheit, Vorlauf und Rücklauf der Wärmepumpe, Drehzahlen von Kompressor
und Pumpen, Ventilstellung, Kompressor-Timer und -Laufzeiten, den
Smart-Grid-Modus (nicht genutzt, gesperrt, normal, bevorzugt, erzwungen; ohne
Zustandsliste die Zahlen 0 bis 4 in dieser Reihenfolge, wie der Regler sie
deklariert, nicht geprüft) und An/Aus-Zustände wie Abtauen oder das
4-Wege-Ventil. Sie sind standardmäßig deaktiviert und wurden an einer echten
Anlage nicht geprüft. Einheit und Zustände, die das Gateway meldet, haben
Vorrang; ein Wert, der entweder eine Temperatur oder ein An/Aus-Zustand ist,
wird zu einer Entität, entschieden durch seine Antwort. Ihre
Kompressorlaufzeiten haben eine Langzeitstatistik, wie die anderen kumulierten
lokalen Laufzeiten; ein niedrigerer Stand nach einem Zurücksetzen des Geräts
startet einen neuen Zyklus, nie eine negative Laufzeit. Sie werden am
bestehenden Heizungsgerät angezeigt.

Ob eine Hybridanlage ihre Volumenströme in denselben Schritten meldet wie
eine Wärmepumpe allein, ist nicht geklärt. Die Volumenströme werden daher so
angezeigt, wie das Gateway sie meldet, nie umskaliert. Die Diagnosedaten
melden, wenn eine Anlage als Hybridanlage erkannt wird, und
kennzeichnen ihre Volumenströme als ungeprüft (siehe
[Diagnose](diagnostics.de.md)). Wenn du eine Hybridanlage hast, vergleiche den
in Home Assistant angezeigten Volumenstrom mit der Anzeige des Geräts und
melde das Ergebnis.

Der Status des Kältekreises zeigt auch die Zustände, die das Gateway selbst
deklariert (zum Beispiel aus, Warmwasser, Pool und Poolheizung), er zeigt
also nicht „unbekannt“, solange die Wärmepumpe ruht. Andere lokale
Zustände nehmen ebenfalls die Werte an, die ihr Gateway deklariert.

Vergleiche einige Werte mit der Anzeige der Wärmepumpe, bevor du dich auf
sie verlässt; die Bedeutung der technischen Werte folgt der offiziellen
Dokumentation der lokalen API.

### Fühlercodes in Entitätsnamen

<a id="sensor-codes-in-entity-names"></a>

Die Namen der Werte, die auf der Anzeige des Reglers einen
Fühlercode haben, enden in jeder Sprache mit diesem Code in Klammern:
*Beschreibung (Code)*. Die deutschen Namen bleiben nah am Wortlaut der
Anzeige (*Zuheizer Stufe 1*, *Leistung Zuheizer*, *Kompressor-Istdrehzahl*).
Ein selbst gesetzter Name bleibt.

| Code | Wert | Name (Deutsch) |
| --- | --- | --- |
| T0 | Vorlauf der Anlage, hinter einem Pufferspeicher der Vorlauf der Heizungsseite (`/heatSources/actualSupplyTemperature`); nur in einer Anlage mit Wärmepumpe | Vorlauftemperatur Anlage (T0) |
| TC1 | Vorlauf nach dem Zuheizer | Vorlauftemperatur primär (TC1) |
| TC3 | Kondensatoraustritt | Austrittstemperatur Kondensator (TC3) |
| TL2 | Luftansaugung | Luftansaugtemperatur (TL2) |
| TW1 | Fühler des Warmwasserspeichers (lokaler Wert und sein Signal) | Speichertemperatur (TW1), Speichertemperatur (TW1, Signal) |
| PC0 | Primäre Heizungspumpe und ihr Durchfluss | Volumenstrom primär (PC0), Primäre Heizungspumpe (PC0) |
| EA0 | Kondensatwannenheizung | Kondensatwannenheizung (EA0) |

Eine neue Installation bekommt Entity-IDs aus diesen Namen, bei deutscher
Systemsprache zum Beispiel `…_vorlauftemperatur_primar_tc1` und
`…_luftansaugtemperatur_tl2`. Bei einer Installation, die von 0.8.x aktualisiert
wurde, endet die Entity-ID der primären Vorlauftemperatur (TC1) weiterhin auf
`…additional_heater_flow_temperature` und die der Luftansaugtemperatur (TL2)
auf `…evaporator_temperature`. Die Temperaturen der Flüssigkeitsleitung behalten die
Codes TR3 und TR4.

Nicht jede Anlage misst mit demselben Pfad dasselbe. Die Vorlauftemperatur der
Anlage trägt T0 nur, wenn sich ein Wärmeerzeuger als Wärmepumpe meldet
(Wärmepumpentyp oder Quellentyp); bei einem Kessel ohne hydraulische Weiche
ist derselbe Pfad der eigene Vorlauf des Kessels, der Name bleibt dort also
*Vorlauftemperatur Anlage*. Einige Namen haben gar keinen Code: der Rücklauf
des Wärmeerzeugers (`/heatSources/returnTemperature`, bei einer Wärmepumpe
TC0, bei einem Kessel aber ein anderer Fühler) und die Warmwassertemperatur
der Cloud (bei den meisten Anlagen der Speicher, bei anderen aber der
Austritt einer Frischwasserstation). Die Zuheizerstufen heißen *Zuheizer
Stufe 1* bis *4* (englisch *Auxiliary heater stage 1* bis *4*) und die
elektrische Leistung *Leistung Zuheizer* (*Auxiliary heater power*), wie auf
der Anzeige.

<!-- site:dashboards -->

## Die Hydraulikkarte für Wärmepumpen verwenden

<a id="using-the-heat-pump-hydraulic-card"></a>

Die [Heat Pump Hydraulic Card](https://github.com/Sturmi77/heatpump-hydraulic-card)
für Home Assistant (`custom:heatpump-hydraulic-card`) hat eine Voreinstellung
`bosch_buderus_heating`. Die Voreinstellung findet die Entitäten über ihre
eindeutigen IDs in der Entitätsregistrierung und verwendet nur aktivierte
Entitäten; Entitätsnamen, Entity-IDs und die Sprache spielen keine Rolle.
Die Voreinstellung deckt Installationen mit nur der Cloud, mit der Cloud und
einem lokalen Zugang und mit nur einem lokalen Zugang ab; dafür braucht sie
Version 0.19.0 oder neuer der Karte
([Pull Request #408](https://github.com/Sturmi77/heatpump-hydraulic-card/pull/408)).
Ältere Versionen der Karte verwenden nur Cloud-Entitäten. Die aktualisierte
Voreinstellung wurde an einer echten Installation live verglichen, während
die Wärmepumpe heizte, und mit aufgezeichneten Zuständen für Abtauen, Warmwasser und
Standby. Mit nur einem lokalen Zugang ist sie an einer echten Installation
ungetestet.

- Die Voreinstellung ordnet über die eindeutige ID zu, geänderte Anzeigenamen
  betreffen sie also nicht.
- Bei einer neuen Installation mit einer einzigen Wärmepumpe werden die
  Starts gesamt (`heatSources:numberOfStarts`) und die Betriebszeit
  Wärmeerzeuger gesamt (`heatSources:workingTime:totalSystem`) deaktiviert angelegt, die
  Voreinstellung führt sie daher nicht mehr unter den zusätzlichen Werten.
  Die Kacheln für Starts und Laufzeit verwenden die eigenen Zähler des
  Wärmeerzeugers (`heatSources:hs1:numberOfStarts:total`,
  `heatSources:hs1:workingTime:total`), die aktiviert bleiben. Bestehende
  Installationen behalten ihre Entitäten.

Eine manuelle Konfiguration unter `entities:` überschreibt die
Voreinstellung. Diese Entitäten passen zu den Schlüsseln der Karte bei einer
Wärmepumpe mit lokalem Zugang (die Entity-IDs hängen von deiner Installation
ab):

| Kartenschlüssel | Entität |
| --- | --- |
| `flow` | Vorlauftemperatur primär (TC1) |
| `return` | Rücklauftemperatur (die Hauptentität, nicht ihre Kopie `… (Cloud)` oder `… (lokal)`) |
| `hc_flow` | Vorlauftemperatur Anlage (hinter einem Pufferspeicher der Vorlauf des Heizkreises) |
| `hc_setpoint` | Vorlauf-Sollwert aktuell |
| `compressor` | Kompressor läuft (Anzeigesignal) |
| `valve` | 3-Wege-Ventil Warmwasser (VW1) |
| `status` | Kältekreis-Status (`defrost` zeigt das Abtauen) |
| `power` | Elektrische Leistung Kompressor und Leistung Zuheizer |
| `heat` | Heizleistung (thermisch) |
| `heater` | Leistung Zuheizer |
| `volume` | Volumenstrom primär (PC0) |
| `hc_volume` | Heizkreis 1 – Volumenstrom (PC1) |
| `hc_pump` | Heizkreispumpe |
| `fan_speed` | Lüfterdrehzahl Außeneinheit (PL3) |
| `source_in` | Luftansaugtemperatur (TL2) |
| `hot_gas` | Heißgastemperatur (TR6) |
| `evap_temp` | Niederdrucktemperatur (JR0) |
| `cond_temp` | Hochdrucktemperatur (JR1) |
| `suction_temp` | Temperatur Saugleitung (TR5) |
| `liquid_temp` | Temperatur Flüssigkeitsleitung Heizen (TR3) |
| `eev` | Expansionsventil VR1 |

Die Temperaturen des Kältekreises für die Details sind standardmäßig
aktiviert, auch nach einem Update von 0.8.x, außer du hast sie selbst
deaktiviert. TC1 und TL2 behalten die Entity-IDs ihrer früheren
Namen (`…_additional_heater_flow_temperature`, `…_evaporator_temperature`).

<!-- site:catalog-2 -->

## Energiezähler

<a id="energy-counters"></a>

Alle Werte sind kumulierte Energie in kWh, keine Momentanleistung.

| Entität | HA-Typ | PointT-Ressource / Teilwert | PointT meldet beschreibbar | In HA steuerbar | Abfrage |
|---|---|---|:---:|:---:|---:|
| Heizung – Erzeugte Wärme | Sensor | `/heatSources/emon/chConsumption` → `outputProduced` | Nein | Nein | 5 min |
| Heizung – Stromverbrauch Wärmepumpe | Sensor | `/heatSources/emon/chConsumption` → `compressor` | Nein | Nein | 5 min |
| Heizung – Stromverbrauch elektrischer Zuheizer | Sensor | `/heatSources/emon/chConsumption` → `eheater` | Nein | Nein | 5 min |
| Heizung – Stromverbrauch | Sensor | `/heatSources/emon/chConsumption` → `electricity`, sonst `compressor + eheater` | Nein | Nein | 5 min |
| Kühlung – Erzeugte Kühlenergie | Sensor | `/heatSources/emon/coolingConsumption` → `outputProduced` | Nein | Nein | 5 min |
| Kühlung – Stromverbrauch Wärmepumpe | Sensor | `/heatSources/emon/coolingConsumption` → `compressor` | Nein | Nein | 5 min |
| Warmwasser – Erzeugte Wärme | Sensor | `/heatSources/emon/dhwConsumption` → `outputProduced` | Nein | Nein | 5 min |
| Warmwasser – Stromverbrauch Wärmepumpe | Sensor | `/heatSources/emon/dhwConsumption` → `compressor` | Nein | Nein | 5 min |
| Warmwasser – Stromverbrauch elektrischer Zuheizer | Sensor | `/heatSources/emon/dhwConsumption` → `eheater` | Nein | Nein | 5 min |
| Warmwasser – Stromverbrauch | Sensor | `/heatSources/emon/dhwConsumption` → `electricity`, sonst `compressor + eheater` | Nein | Nein | 5 min |
| Wärmepumpe einer Hybridanlage oder einer Anlage mit mehreren Wärmeerzeugern: Heizung und Warmwasser – Erzeugte Wärme, Stromverbrauch Wärmepumpe und die weiteren Zähler der Sammlung (benannt mit der Nummer ihres Wärmeerzeugers, etwa *Wärmepumpe 2 – Heizung – Erzeugte Wärme*; bei nur einem Wärmeerzeuger keine: die Zähler oben zeigen dieselben Werte; sie bleiben, wenn etwas auf eine Hybridanlage oder einen Kessel hindeutet, etwa ein Hybrid-System- oder Wärmeerzeugertyp, ein Hybridmanager oder ein Brenneranteil in der Sammlung des Gateways; ohne Entität werden sie nur gelesen, solange eine Berechnung sie braucht, siehe [Anfrageverhalten](request-behavior.md)) | Sensoren | `/heatSources/{hs}/emon/chConsumption`, `/heatSources/{hs}/emon/dhwConsumption` → `outputProduced`, `compressor`, … | Nein | Nein | 5 min |
| Gesamt – Erzeugte Wärme | Sensor | `/heatSources/emon/totalConsumption` → `outputProduced` | Nein | Nein | 5 min |
| Gesamt – Stromverbrauch Wärmepumpe | Sensor | `/heatSources/emon/totalConsumption` → `compressor` | Nein | Nein | 5 min |
| Gesamt – Stromverbrauch elektrischer Zuheizer | Sensor | `/heatSources/emon/totalConsumption` → `eheater` | Nein | Nein | 5 min |
| Gesamt – Stromverbrauch | Sensor | `/heatSources/emon/totalConsumption` → `electricity`, sonst `compressor + eheater` | Nein | Nein | 5 min |
| Gesamt – Umweltenergie (berechnet) | Sensor | `/heatSources/emon/totalConsumption` → `outputProduced - compressor - eheater` | Nein | Nein | 5 min |
| Heizung – Umweltenergie (berechnet) | Sensor | `/heatSources/emon/chConsumption` → `outputProduced - compressor - eheater` | Nein | Nein | 5 min |
| Warmwasser – Umweltenergie (berechnet) | Sensor | `/heatSources/emon/dhwConsumption` → `outputProduced - compressor - eheater` | Nein | Nein | 5 min |
| Pool – Umweltenergie (berechnet) | Sensor | `/heatSources/emon/poolConsumption` → `outputProduced - compressor - eheater` | Nein | Nein | 5 min |

Die berechnete Umweltenergie wird nur angelegt, wenn alle drei benötigten
Rohwerte vorhanden und gültig sind, für Gesamt, Heizung, Warmwasser und Pool
(dieselbe Formel in jedem Bereich). Die Entitäten von Heizung, Warmwasser und
Pool sind standardmäßig deaktiviert; Kühlung hat keine Umweltenergie. Ein
negatives oder unvollständiges Ergebnis wird nicht als Messwert angeboten und
startet keinen neuen Zählerzyklus. Meldet die Sammlung Brennerenergie über
null oder wird ein Hybridmanager erkannt, ist die Wärme des Kessels nicht
von der der Wärmepumpe getrennt; Umweltenergie und Arbeitszahlen sind dann
unbekannt, weil der Kesselanteil nicht bekannt ist, mit dem Attribut
`reason: burner_share`. Wo die Wärmepumpe eigene Wärme- und Stromzähler
unter ihrem Wärmeerzeuger meldet (`/heatSources/hs2/emon/totalConsumption`
und die Sammlungen für Heizung und Warmwasser), ist der Wert stattdessen
diese Wärme minus dieser Strom, mit dem Attribut
`basis: heat_pump_counters`; siehe [Berechnete Werte](calculated-values.de.md).
Die Entität gibt es bei einer solchen Hybridanlage auch
dann, wenn die Sammlung des Gateways überhaupt keine Teile `compressor` und
`eheater` meldet (sie zählt Wärme, Brenner und Hilfsstrom des Kessels,
#138): Sie wird angelegt, wenn die eigene Sammlung der Wärmepumpe für dieselbe
Betriebsart Wärme und Strom meldet, aktiviert für Gesamt und deaktiviert für
Heizung und Warmwasser wie oben, unter derselben eindeutigen ID; bei einer
negativen Differenz hat sie keinen Wert. Ein Nutzer mit einer Wärmepumpe zum
Heizen und Kühlen hat bestätigt (Diskussion #111), dass die
Werte für Heizung und Warmwasser bis auf die letzte Stelle seiner eigenen
Berechnung entsprechen und dass Gesamt beide plus die Kühlenergie ergibt.

Die Entität für den Gesamtstrom meldet `value_source: direct`, wenn PointT
`electricity` liefert. Fällt sie auf die vollständige Summe von
`compressor` und `eheater` zurück, meldet sie `value_source: calculated`
und dokumentiert die Formel in ihrem Attribut `calculation`. Ihr
Entitätsname bleibt stabil, weil sich die Quelle zwischen Antworten ändern
kann. Die eigene Sammlung eines Wärmeerzeugers (`/heatSources/hsN/emon/...`),
die überhaupt keinen Teil `eheater` meldet, zählt `compressor` allein (die
Wärmepumpe einer Hybridanlage hat keinen Heizstab, #138): Sie bekommt keine
eigene Stromentität, die Kompressor-Entität ist ihr Strom (auch für die
Statistik der Arbeitszahlen), und eine vor dem ersten Wert angelegte
Stromentität zeigt den Kompressor (`calculation: compressor`).

### Zuheizerwerte sind berechnet

<a id="auxiliary-heater-values-are-calculated"></a>

*Leistung Zuheizer* (`/heatSources/eHeater/powerElecActual` und ihr grober
Wert) und die Zähler *Stromverbrauch elektrischer Zuheizer* (`eheater` in
`/heatSources/emon/…`) sind nicht gemessen. Der Regler berechnet sie aus der
Stufe, die er einschaltet, und der Nennleistung des Heizstabs (Stufe ×
Nennleistung) und summiert sie über die Zeit auf. Sie zeigen die Leistung,
die der Regler anfordert, nicht die Leistung, die fließt: Mit
ausgeschalteten Sicherungen des Heizstabs oder ausgelöstem
Sicherheitstemperaturbegrenzer zeigt der Regler weiterhin 3, 6 oder 9 kW und
zählt weiterhin die Energie. An meiner Anlage zeigte eine
Extra-Warmwasserladung mit ausgeschalteten Sicherungen des Heizstabs etwa 20
Minuten lang 3 → 6 → 9 kW, und der Warmwasserzähler des Heizstabs stieg um
2,62 kWh, während sich der Speicher nicht schneller aufheizte als ohne
Heizstab. Die Stromentitäten, die `eheater` enthalten, der aktuelle COP und
die Arbeitszahlen tragen denselben berechneten Anteil (siehe
[Berechnete Werte](calculated-values.de.md#aktuelle-leistungszahl)). Für den echten
Verbrauch des Heizstabs verwende einen Energiezähler in seinem Stromkreis.
Namen, Einheiten und Entity-IDs bleiben, wie sie sind.

Bei einem Kessel oder einer Hybridanlage (die Sammlung meldet einen Teil
`burner`, eine Hybridanlage wird erkannt, oder die Anlagenart ist `boiler`
oder `hybrid`) ist ein Gesamtstrom, der direkt aus dem Teil `electricity`
der Sammlung stammt, der eigene Hilfsstrom des Kessels: Er heißt zum Beispiel
*Gesamt – Kessel-Hilfsstrom* (englisch *Total – Boiler auxiliary
electricity*) und trägt das Attribut `heat_generator: boiler`. Der
Brennerteil heißt *Brenner* (englisch *Burner*) und trägt dasselbe
Attribut. Der Strom einer Wärmepumpe, auch einer, der aus `compressor` und
`eheater` summiert wird, behält seinen Namen. Der Name folgt der Erkennung
beim Einrichten der Entität (nach einem Neuladen); Entity-IDs und Statistik
bleiben dieselben, und ein eigener Name bleibt.

Bei einer Hybridanlage (ein Hybridmanager oder eine Hybridanlage wird
erkannt, oder die Anlagenart ist `hybrid`) ist die erzeugte Wärme der
Gateway-Sammlungen für Gesamt, Heizung und Warmwasser die Wärme des Kessels;
die Wärmepumpe zählt ihre eigene unter ihrem Wärmeerzeuger. Diese drei
Entitäten sind nach dem Kessel benannt, zum Beispiel *Kessel –
Gesamt – Erzeugte Wärme* (englisch *Boiler – Total – Heat produced*), ebenso
ihre Zeitraum-Entitäten und Statistiken (siehe
[Anlagenaufzeichnungen](recordings.de.md#die-wärmepumpe-einer-hybridanlage)).
Eindeutige IDs bleiben; die Entity-IDs folgen den Namen, bei einer
bestehenden Installation einmalig mit dem Update auf 0.9.3 (siehe
[Entity-IDs folgen den Namen](#entity-ids-follow-the-names)), und ein eigener
Name bleibt. Ein Kessel allein und eine Wärmepumpe behalten die Namen.

### Energie, geschätzt aus der aktuellen Leistung

<a id="energy-estimated-from-current-power"></a>

Manche Geräte melden die aktuelle Leistung eines Wärmeerzeugers
(`/heatSources/{hs}/actualPower`, kW), aber keinen Verbrauchs- oder
Energiezähler. Für jeden solchen Wärmeerzeuger, und nur wenn weder der
Wärmeerzeuger noch die Anlage einen eigenen Zähler hat (`…Consumption` oder
`emon/…`), legt die Integration **Energie (geschätzt aus aktueller
Leistung)** an. Sie summiert die gemeldete Leistung über die Zeit auf (eine
linke Riemann-Summe: Jeder Wert zählt bis zum nächsten) und meldet kWh mit
der Zustandsklasse `total_increasing`. Die Attribute geben an, dass der Wert
eine Schätzung ist, sowie die Methode, das Abfrageintervall und die längste
Lücke, die noch gezählt wird.

Es ist eine Schätzung, kein Zählerstand:

- Die Genauigkeit hängt vom Abfrageintervall ab; kurze Änderungen zwischen
  zwei Werten werden nicht gesehen.
- Zwei Werte werden nur verbunden, wenn sie höchstens drei
  Abfrageintervalle und höchstens 30 Minuten auseinanderliegen. Über eine
  längere Lücke, einen nicht verfügbaren oder abgelaufenen Wert, einen
  Fehlerwert, negative Leistung oder einen Wechsel zwischen lokalem und
  Cloud-Wert wird nichts gezählt; die Summe bleibt, wo sie war, und das Zählen
  beginnt mit dem nächsten Wert neu.
- Es ist nicht bestätigt, ob die gemeldete Leistung die Brennstoffzufuhr (zum
  Beispiel Gas) oder die abgegebene Wärme ist. Der Name sagt daher keines von
  beiden.
- Die Summe sinkt nie und übersteht Neustarts; der erste Wert nach einem
  Neustart setzt nur den neuen Startpunkt.

Die Entität ist standardmäßig deaktiviert und zählt erst ab dem Moment, in
dem sie aktiviert wird; frühere Zeiträume lassen sich nicht nachtragen. Um
sie im Energie-Dashboard zu verwenden, aktiviere sie, warte auf die erste
Statistik (bis zu einer Stunde) und füge sie zum Beispiel unter Gasverbrauch
hinzu, das kWh annimmt. Ich habe diese Entität an einem echten Gerät noch
nicht bestätigt.

<!-- site:energy-dashboard -->

## Energie-Dashboard

<a id="energy-dashboard"></a>

Welche Entitäten du im Energie-Dashboard von Home Assistant verwendest
(Einstellungen → Dashboards → Energie):

| Zweck | Entität | Zustandsklasse |
|---|---|---|
| Strom der Wärmepumpe (*Einzelne Geräte*) | **Gesamt – Stromverbrauch**; für die Aufteilung **Heizung – Stromverbrauch** und **Warmwasser – Stromverbrauch** | `total_increasing` |
| Elektrischer Zuheizer allein | *… – Stromverbrauch elektrischer Zuheizer* | `total_increasing` |
| Gas eines Kessels an einem K30/K40-Gateway, dessen Energiezähler einen Brennerteil melden | *… – Brenner* (unter Gasverbrauch, kWh) | `total_increasing` |
| Gas, wo das Gerät nur die aktuelle Leistung meldet | **Energie (geschätzt aus aktueller Leistung)** (siehe oben) | `total_increasing` |
| Wallbox | **Insgesamt geladene Energie** (siehe [Wallboxen](pointt-wallboxes.md)) | `total_increasing` |
| Erzeugte Wärme | *… – Erzeugte Wärme* | `total` |
| Erzeugte Wärme ohne die Abtau-Einbrüche | *Netto-Wärme Heizen/Warmwasser/Pool (berechnet)*, standardmäßig deaktiviert (siehe [Berechnete Werte](calculated-values.de.md#netto-wärmezähler)) | `total_increasing` |

Hinweise:

- Die Wärmezähler haben die Zustandsklasse `total` und nicht
  `total_increasing`, weil die erzeugte Wärme kurz fällt, während die
  Wärmepumpe abtaut. Mit `total_increasing` würde ein solcher Einbruch als
  neuer Zählerzyklus gelten. Home Assistant zeichnet den Einbruch als kleine
  negative Menge auf, das Dashboard kann daher kleine negative Stundenwerte
  der Wärme zeigen. Wärme ist kein Strom: Die Netz- und Gasfelder des
  Dashboards sind nicht der Platz dafür, und die Netto-Wärmezähler liefern
  dieselben Werte ohne die Einbrüche.
- Fällt der Quellzähler einer `total_increasing`-Entität nach einem
  Zurücksetzen oder einem Gerätetausch auf einen niedrigeren Wert, beginnt
  Home Assistant einen neuen Zählerzyklus und zeichnet keinen negativen
  Verbrauch auf. Bei einer `total`-Entität erscheint ein solches
  Zurücksetzen als eine große negative Menge; korrigiere sie unter
  Entwicklerwerkzeuge → Statistiken (passe die Summe dieser Statistik an).
  Ein einzelner niedriger oder Nullwert gilt nicht als Zurücksetzen (siehe
  oben).
- Eine neue oder neu aktivierte Entität erscheint in der Auswahl des
  Dashboards nach ihrer ersten Statistik, das kann bis zu einer Stunde
  dauern. Frühere Zeiträume lassen sich nicht nachtragen.
- Verwende deinen Netzzähler als Netzbezug des Dashboards. Der Strom der
  Wärmepumpe ist darin enthalten; füge ihn nur als einzelnes Gerät hinzu,
  nicht als zweite Netzquelle.
- Gaskessel: Füge nur eine Gasquelle hinzu. Wo die Energiezähler einen
  Brennerteil melden, verwende *… – Brenner*; die Schätzung aus der aktuellen
  Leistung gibt es nur, wo es keinen solchen Zähler gibt. Die
  Zeitraum-Entitäten *Brennerenergie* der Aufzeichnungen (gestern, Monat,
  Jahr) haben keine Zustandsklasse und gehören nicht ins Dashboard. Der
  Hilfsstrom des Kessels (*… – Kessel-Hilfsstrom*) ist Strom, höchstens ein
  einzelnes Gerät. Den Cloud-Energieverlauf der Raumregler
  (`/energy/history`) liest die Integration an K30/K40-Gateways nicht: Keine
  mir bekannte Anlage meldet ihn dort.
- Die Energiezähler von K30/K40-Gateways kommen aus der Cloud in ganzen kWh,
  und die Stundenwerte der Cloud können ein bis zwei Stunden später
  eintreffen. Die letzten Stunden des Dashboards können daher zu niedrig
  wirken und später aufholen, und ein Tag kann um etwa 1 kWh von der Anzeige
  am Gerät abweichen.

### Starts pro Tag und CO2 mit den Bordmitteln von Home Assistant

<a id="starts-per-day-and-co2-with-home-assistants-own-tools"></a>

Ich lege dafür keine Entität an; Home Assistant kann beides aus den
Entitäten oben ermitteln.

- *Starts pro Tag:* Lege einen Helfer vom Typ *Verbrauchszähler* (Utility
  Meter) an (Einstellungen → Geräte & Dienste → Helfer → Helfer erstellen →
  Verbrauchszähler) mit dem Zähler *Anzahl der Starts* des Wärmeerzeugers als
  Eingangssensor und einem täglichen Rücksetzzyklus. Sein Zustand ist die
  Zahl der Starts seit Mitternacht, und der Wert des letzten Zyklus bleibt
  als Attribut erhalten. Viele Starts pro Tag mit kurzen Laufzeiten deuten auf
  Takten hin.
- *CO2:* Das Energie-Dashboard zeigt den CO2-Anteil des Netzstroms, wenn du in
  den Netzeinstellungen des Dashboards eine CO2-Signalquelle hinzufügst (zum
  Beispiel die Integration *Electricity Maps* von Home Assistant). Diese
  Integration ruft dafür keinen externen Dienst auf und hat dafür kein Konto
  und keinen Schlüssel. Der Strom der Wärmepumpe ist Teil des Netzbezugs, den
  du dort eingetragen hast. Ein fester CO2-Faktor je Wärmeerzeuger wird nicht
  angeboten; eine CO2-Signalquelle im Energie-Dashboard bildet den
  tatsächlichen Strommix ab.

<!-- site:catalog-3 -->

## Berechnete Werte

<a id="calculated-values"></a>

Die Aktivität jedes Heizkreises (auch die `hvac_action` der Klimaentitäten),
die Abtauvorgänge einer Wärmepumpe, Netto-Wärmezähler ohne die
Abtau-Einbrüche, die durchschnittliche Laufzeit je Start, der Vorlauf über
seinem Sollwert, der aktuelle COP, die Arbeitszahlen je Zeitraum, die
Spreizung des Primärkreises, die Luftqualitätsstufe einer Lüftungszone und
der Zustand eines Solarkreises werden aus Werten ermittelt, die die Integration
ohnehin liest. Jede Entität trägt „(berechnet)“ im Namen und führt ihre
Eingänge in `derived_from` auf. Die Regeln, die Voreinstellungen und ihre
Grenzen stehen unter [Berechnete Werte](calculated-values.de.md).

## Optionale Fähigkeiten

<a id="optional-capabilities"></a>

Die folgenden nur lesbaren Familien werden aus einem begrenzten Pfadkatalog
abgefragt. Es wird nicht vorausgesetzt, dass es sie gibt. Ein fehlender Pfad,
eine Antwort HTTP 403/404 oder ein unpassender Werttyp legt keine Entität und
keine wiederkehrende Anfrage an. Neue Felder bleiben Diagnose, bis ihre
Bedeutung an echten Geräten bestätigt ist.

| Bereich | PointT-Ressourcen | Typische Entitäten | Abfrage |
|---|---|---|---:|
| Heizkreis | `/heatingCircuits/{hc}/actualHumidity`, `actualSupplyTemperature` (oder `actualSupplyTemp`, wo der Kreis es aufführt), `roomtemperature`, `awayTemperature` | Feuchte- und Temperatursensoren | 60 s |
| Heizkreis-Boost | `boostMode`, `boostDuration`, `boostRemainingTime`, `boostTemperature` | Boost-Zustand, Dauer, Restzeit und Temperatur | 60 s oder 5 min, wenn beschreibbar |
| Heizkreis-Kühlung | `cooling/controlType`, `operationMode`, `outdoorThreshold`, `roomTempSetpoint`, `manualRoomSetpoint`, `temporaryRoomSetpoint`, `temperatureLevels/on` | Kühlstatus, Schwellen und Sollwerte | 60 s oder 5 min, wenn beschreibbar |
| Heizkreis-Details | `openWindowDetection/enabled`, `openWindowDetection/status`, `operationSetpoints`, `pumpModulation`, `setpointOptimization`, `suWiThreshold`, `suWiCoolingThreshold`, `temporaryRoomSetpoint` | Status, Modulation, Schwellen und strukturierte Einzelwerte | 60 s bis 15 min |
| Warmwasser | `/dhwCircuits/{dhw}/manualsetpoint`, `operationSetpoints`, `learningWeek`, `safetyTemperature`, `waterTotalConsumption` | Sollwerte, Konfiguration und Verbrauch | 5 bis 15 min; Verbrauch 5 min |
| Frischwasserstation | `currentFriwaSupplyTemperature`, `friwaPrimaryPumpModulation`, `inletTemperature`, `outletTemperature`, `outTemp`, `volumeFlow`, `numberOfShowersAvailable` | Temperaturen, Pumpenleistung, Durchfluss und verfügbare Duschen | 60 s |
| Service-Fühler Warmwasser | `/dhwCircuits/{dhw}/sensor/{name}` | Temperaturen von Luftkasten, Abgas, Speicher und Wärmetauscher; Druck, Lüfter, Gas und Wasserdurchfluss | 60 s bis 15 min |
| Wärmeerzeuger | `/heatSources/{hs}/electricityTotalConsumption`, `operationHours`, `emon/totalConsumption` | Strom, Betriebsstunden und Energiezähler je Wärmeerzeuger | 5 bis 15 min |
| Hybridanlage | `/heatSources/hybrid/*`, `/system/energyTariff/*` | Aktiver Wärmeerzeuger, Bivalenzpunkt, Strategie, Außenzustand, Variante und Erinnerungszustand sowie die Energiepreise; eine Strategieauswahl und Preis-Zahlen (Strom, Gas, Öl und die Einspeisevergütung, die `energyTariff/pv` ist), wenn die Cloud sie als beschreibbar meldet (eine fehlende Grenze gilt als 0 bzw. 1000); Gas und Öl folgen der Gateway-Familie und dem Wärmeerzeugertyp, die Strategie bietet ohne Liste zwei Grundstrategien an, und eine XCU mit alter K30/K40-Firmware sperrt beides mit einer Reparaturmeldung; die Strategie ist standardmäßig aktiviert, die Preise bleiben deaktiviert; der Bivalenzpunkt als Zahl und die Energiepreis-Erinnerung als Schalter mit Datum (frühestens morgen), alle deaktiviert, wo die Cloud sie als beschreibbar meldet; das Schreiben des Strompreises ist an einer echten Installation bestätigt, die anderen Bedienelemente sind erwartet, aber ungetestet (siehe [Heizungsbedienung](heating-controls.md#hybridanlagen-strategie-und-energiepreise)). An einem Raumregler einer Hybridanlage der leise Betrieb `/heatSources/hybrid/lowNoise/shortcut`: ein Sensor und, wo beschreibbar, eine Betriebsartauswahl und eine Dauer-Zahl, beide standardmäßig aktiviert (siehe [Heizungsbedienung](heating-controls.md#hybridanlagen-am-raumregler-leisemodus)) | 60 s bis 15 min; Rücklesen nach einer Änderung |
| Pool über Wärmeerzeuger | `/heatSources/poolTemperature`, `poolSetpointTemperature`, `poolStatus` | Pooltemperatur, Sollwert und Zustand; der Sollwert als Zahl (standardmäßig aktiviert), wenn das Gateway ihn als beschreibbar mit Grenzen meldet (siehe [Heizungsbedienung](heating-controls.md#flüstermodus-leiser-betrieb-und-pool)) | 60 s |
| Anlage | `/system/healthStatus`, `appliance/*`, `iSRC/installationStatus`, `sensors/temperatures/*` | Zustand, Gerätemetadaten, Installationsstatus und Temperaturen | 60 s (die Außentemperatur `outdoor_t1` 15 min) oder nur beim Start |
| Geräusch und Leistung | `/system/lowNoise/*`, `silentMode/*`, `powerGuard/active`, `powerLimitation/active` | Betriebszustand, eingestellte Zeit/Dauer, Leistungsreduzierung und eine an Fähigkeiten gebundene Auswahl für den Silent-Modus; Zahlen für die Leistungsreduzierung und die Start- und Stoppzeit des Silent-Modus-Fensters, eine Auswahl für den leisen Betrieb und eine Zahl für dessen Dauer, standardmäßig aktiviert und nur, wenn das Gateway sie als beschreibbar mit Grenzen oder einer Liste meldet (siehe [Heizungsbedienung](heating-controls.md#flüstermodus-leiser-betrieb-und-pool)) | 60 s bis 15 min; Rücklesen nach einer Änderung |
| Variabler Tarif | `/system/variableTariff/ch/*`, `dhw/*`, `currentPriceCatagorization`, `priceInfo`, `tariffId` | Aktuelle Kategorie, Optimierungszustand, preisabhängige Sollwerte und Status; die beschreibbaren Einstellungen als Bedienelemente (Sollwerte für mittleren, niedrigen und hohen Preis als absolute Zahlen, vier Schalter, der Tarif nur mit einer Liste), die beiden Optimierungsschalter standardmäßig aktiviert, die anderen deaktiviert; eine Taste zum Abmelden des Tarifs (deaktiviert); die Preisliste als ein Sensor je Teil des aktuellen Eintrags (der Preis aktiviert mit den Preisen des Tages als Attribut, die anderen deaktiviert; die Liste des Tages zusätzlich einmal am Tag mit `?interval=` gelesen) und die aktuelle Preisstufe als niedrig, neutral oder hoch; erwartet, aber ungetestet (siehe [Heizungsbedienung](heating-controls.md#variabler-stromtarif)) | 60 s bis 15 min; Rücklesen nach einer Änderung |
| Solar | `/solarCircuits/{sc}/collectorTemperature`, `dhwTankBottomTemperature`, `dhwTankTemperature`, `maxCylinderTemperature`, `maxTemperatureReached`, `pumpModulation`, `solarYield` | Temperaturen, Pumpenleistung, Grenzzustand und Ertrag; die Speichertemperatur, die ein Solarkreis meldet (`dhwTankTemperature`), wird als optionaler Wert gelesen und als *Speichertemperatur Solar* angezeigt (aktiviert, °C; erwartet, an einer echten Installation ungetestet) | 60 s; Ertrag 5 min |
| Pool | `/pool/currentTemp`, `setpointTemp`, `enabled`, `additionalHeater/poolMode` | Temperatur, Sollwert, Aktivierungszustand und Zuheizer-Betriebsart; eine Sollwert-Zahl (°C, gemeldete Grenzen und Schrittweite) und ein An/Aus-Schalter, wenn die Cloud sie als beschreibbar meldet (der Schalter nur für genau `on`/`off`); außerdem eine Auswahl für die Pool-Betriebsart über die Werte, die das Gateway aufführt (standardmäßig aktiviert) | 60 s bis 15 min; Rücklesen nach einer Änderung |
| Lüftung | `/ventilation/operationModes/manual/fanSetpoint`, `/ventilation/{zone}/*` | Lüfterstufen, Filterzeit, Grenzen für Luftqualität/Feuchte, Betriebsart und Zulufttemperatur; eine Auswahl für die Betriebsart (standardmäßig aktiviert; nur die Betriebsarten, die das Gerät aufführt, siehe [Lüftung](heating-controls.md#lüftung-betriebsart-und-filterlaufzeit)) und eine Zahl für die maximale Filterlaufzeit (deaktiviert), beide, wenn die Cloud sie als beschreibbar meldet; ein Schalter für die Freigabe des Sommer-Bypasses (`summerBypass/enable`, die manuelle Freigabe, nicht die Klappenstellung) und eine Zahl für die Dauer des Sommer-Bypasses, beide deaktiviert, erwartet, an einer echten Installation ungetestet; eine Zahl für den Luftvolumenstrom jeder Stufe und Auswahlfelder für den Bedarf nach Luftqualität und Luftfeuchtigkeit, alle deaktiviert, wenn die Cloud sie als beschreibbar meldet (erwartet, an einer echten Installation ungetestet); an einem iCom-Gateway oder einem ModBus-Bus wird die Lüftung nur gelesen und hat keines dieser Bedienelemente (siehe [Lüftung](heating-controls.md#lüftung-betriebsart-und-filterlaufzeit)); die Abluftventilatorstufe ist ein nur lesbarer Sensor, und die nur lesbaren Werte für Bedarf, Luftqualität, Feuchte und Temperatur sind deaktivierte Diagnosesensoren | 60 s bis 15 min; Rücklesen nach einer Änderung |
| Raumzonen | `/zones/{zone}/*` | Durchschnittstemperatur/-feuchte, Sollwert, Kindersicherung, Heiz-/Kühlbetrieb und vorübergehender Sollwert; eine Klimaentität je Zone und eine Taste „Vorübergehenden Sollwert aufheben“ (siehe [Zonenbedienung](zone-controls.md#zonen-klima)); die Kindersicherung zeigt Aktiv/Inaktiv, ein Schalter **Kindersicherung** (standardmäßig aktiviert, nur wenn der Regler den Pfad als beschreibbar mit genau diesen beiden Werten meldet), und Feuchte-Platzhalter (`0`, `-1`, `255` …) werden als unbekannt angezeigt (siehe [Zonenbedienung](zone-controls.md#kindersicherung-und-luftfeuchte)) | 60 s bis 15 min; Rücklesen nach einer Änderung |
| Raumgeräte | `/devices/{device}/*` | Raumtemperatur/-feuchte, Batterie, Verbindungszustand, Fehler und statische Geräteinformationen; ein Binärsensor *Batterie schwach* (Diagnose, aktiviert), ein Sensor *Funksignal* in dB (Diagnose, deaktiviert) und *Funkverbindung unterbrochen seit* als Zeitstempel (unbekannt, solange der Regler seinen Platzhalter meldet); an einem Zonenregler sind die Entitäten nach der Zone des Geräts benannt (siehe [Zonenbedienung](zone-controls.md#funk-raumgeräte)); ein Funksignal ohne Einheit wird in dB gelesen; die Zone eines Geräts, die angemeldeten Funkgeräte je Geräteart und die Aktionen für Zonen beschreibt [Zonenbedienung](zone-controls.md#namen-symbole-und-funkgeräte-der-zonen) | Temperatur und Feuchte reihum alle 1 bis 5 Minuten ([Funkgeräte reihum](request-behavior.md#radio-devices-read-in-turn)), übrige Werte 5 min bis nur beim Start |
| Photovoltaik | `/pv/enable`, `/pv/surplusAvailable` | Zustände für Aktivierung und Überschuss | 60 s bis 15 min |

Das Zurücksetzen des Filters eines Lüftungsgeräts wird nicht als
Bedienelement angeboten.

Bekannte Prozent-Ressourcen erhalten nur dann eine inhaltliche Geräteklasse
von Home Assistant, wenn sowohl ihr genauer PointT-Pfad als auch die Einheit
`%` passen. Das betrifft die Feuchtewerte von Heizkreis, Zone, Raumgerät und
Lüftung sowie die Batteriestände der Raumgeräte. Pumpenmodulation,
Lüfterleistung, Funksignal, Update-Fortschritt und Leistungsreduzierung
bleiben allgemeine Prozentwerte, weil sie andere physikalische oder technische
Bedeutungen haben. Bosch und Buderus verwenden dieselben PointT-Pfade; eine
Entität wird trotzdem nur angelegt, wenn die verbundene Installation den Pfad
tatsächlich bereitstellt.

Der Katalog macht aus einem neu erkannten beschreibbaren Feld nicht
automatisch ein Bedienelement in Home Assistant. Bedienelemente erfordern
eine eigene Freigabeliste, sichere Grenzen, eine genaue Wertzuordnung und
einen erfolgreichen Test von Schreiben und Rücklesen.

Drei optionale Ressourcen sind als Bedienelemente freigegeben, nachdem ihre
Live-Verträge an einer echten K40-Installation bestätigt wurden. Der
Silent-Modus erfordert die vollständige Wertemenge `off`, `auto`, `on`. Die
Betriebsart des Zuheizers erfordert `off`, `manual`, `auto`. Die maximale
Vorlauftemperatur erfordert vollständige numerische PointT-Grenzen innerhalb
des weiten Plausibilitätsbereichs der Zahlen-Bedienelemente. Passende nur
lesbare Sensoren bleiben als deaktivierte Diagnose-Entitäten verfügbar; die
Zahl für die maximale Vorlauftemperatur ist ebenfalls standardmäßig
deaktiviert, weil sie eine Grenze auf Installateurebene ändert.

Die eigenen `/recordings/...` der Anlage werden als Zeitraum-Entitäten
angezeigt (gestern, vorheriger und aktueller Monat und Jahr) und können auf
Wunsch in die Langzeitstatistik importiert werden; siehe
[Anlagenaufzeichnungen](recordings.de.md).

## Sensible Diagnosewerte

<a id="sensitive-diagnostic-values"></a>

Seriennummer, Gateway-UUID, Land (auch das Land der Wärmepumpe an einem
iCom-Gateway mit Wärmepumpe) und bereinigte Systeminformationen werden als
standardmäßig deaktivierte Diagnose-Entitäten angelegt. Sie erscheinen nur,
wenn du sie bewusst aktivierst. Die Entität *Systeminformationen* enthält nie
die Platzfelder (`Tok`) von `/system/info`; Platz und Typnummer jeder
Komponente erscheinen nur im Attribut `components` des
Wärmeerzeuger-Sensors. Die WLAN-Signalstärke, IP- und MAC-Adressen, die
Annahme der Nutzungsbedingungen, die Systemzeit und die abgeschlossenen
Einrichtungsschritte sind ebenfalls deaktivierte Diagnosesensoren; ihre Werte
bleiben aus der Diagnose und aus der gespeicherten Liste der erkannten Werte
heraus. WLAN-Netzwerknamen und -Listen, Lizenztext, Funkkennungen, Schlüssel
und weitere administrative Daten bleiben vollständig ausgeschlossen. Container-Ressourcen werden nur für die dynamische Erkennung
verwendet.

Der Identifikationsschlüssel des Gateways (`identificationKey`) bekommt keine
Entität, obwohl die Integration sonst jeden Wert liest: Als Entität stünde er
im Verlauf, in Sicherungen und in Diagnosen. Das Anlernfenster für
Funkgeräte (`/devices/inclusionTime`) wird weder gezeigt noch geöffnet: Ein
offenes Fenster lässt neue Funkgeräte in die Anlage, daher bleibt das
Anlernen in der App.

Der Zustand von *Systeminformationen* ist ein kurzer Text aus Produkt- oder
Modulname und Version, zum Beispiel `K40 · Version 15.00.01`. Weitere
bereinigte Details sind Attribute derselben Entität. Die Ressource wird nur
beim Start gelesen.
