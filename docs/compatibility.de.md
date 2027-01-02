# Unterstützte Systeme

## Home Assistant

Die Integration braucht Home Assistant 2026.5.0 oder neuer: Ab dieser Version
kann ein Einrichtungsdialog direkt mit dem lokalen Zugang des neuen Eintrags
weitermachen. Die automatischen Prüfungen führen die vollständige Testreihe
mit Home Assistant 2026.5.4, 2026.9.2 und der aktuellen Version aus.

Home Assistant erlaubt eine Verbindungsklasse (`iot_class`) je Integration.
Diese ist als *cloud polling* registriert, obwohl ein K40/MX400 und ein
iCom-Gateway auch nur mit einem lokalen Zugang funktionieren, ohne die Cloud.

## Unterstützte Systeme im Überblick

**Was auf welchem Gateway funktioniert:**

| Gateway oder Gerät | Cloud | Lokale Werte | Lokale Änderungen | Ohne Cloud-Konto |
|---|:---:|:---:|:---:|:---:|
| [**K40/K40RF**](systems/mx400-k40.de.md) – Internetmodul MX400, Connect-Key K40 RF | ✅ | ✅ | über die Cloud | ✅ Werte |
| [**iCom**](systems/km200-icom.de.md) – KM200, KM100, KM50, IP inside, MB LAN 2/LANi, IP-Modul von IVT/Bosch | ✅ | ✅ | ✅ | ✅ |
| [**K30/K30RF**](systems/mx300-k30.de.md) – Internetmodul MX300, Connect-Key K30 RF | ✅ | – | – | – |
| [**K21/K21RF**](systems/mx300-k30.de.md#was-ist-mit-mx210-und-mx220-k21k21rf) – Internetmodul MX210/MX220, Connect-Key K21 | ✅ | – | – | – |
| [**Raumregler**](systems/room-controllers.de.md) – TC100.2, EasyControl CT200 | ✅ | – | – | – |
| [**Wallboxen**](pointt-wallboxes.md) – Power Charge 7000i S | ✅ | – | – | – |
| [**Klimageräte und Luft**](systems/more-devices.de.md) – Klimageräte, Luftentfeuchter, Luftreiniger | ✅ | – | – | – |
| [**Wasser**](systems/more-devices.de.md) – Warmwasserbereiter, WE800i und andere Wasserenthärter | ✅ | – | – | – |

<sub>Der lokale Zugang auf K40/K40RF braucht die Gateway-Firmware 15.00.01 oder neuer.</sub>

**Zugänge je Gateway:** Der Cloud-Zugang ist das App-Konto (SingleKey ID) oder
die Open Web API (ein eigener Schlüssel); jede Anlage nutzt einen davon,
allein oder zusammen mit dem lokalen Zugang.

| Gateway oder Gerät | App-Konto | Open Web API | Lokaler Zugang |
|---|:---:|:---:|:---:|
| K40/K40RF (MX400) | ✅ | ✅ | ✅ |
| K30/K30RF (MX300) | ✅ | ✅ | – |
| K21/K21RF (MX210/MX220) | ✅ | – | – |
| iCom (KM200, IP-Modul und die übrigen oben) | ✅ | – | ✅ |
| Raumregler, Wallboxen, Klimageräte, Luft und Wasser | ✅ | – | – |

Dieselbe Tabelle entscheidet, welche Zugänge der Einrichtungsdialog anbietet.
Welcher zu deiner Anlage passt: [Welcher Zugang passt zu mir?](access-guide.de.md);
Grenzen der Open Web API: [Open Web API](open-web-api.de.md#welche-anlagen).

Die Integration nutzt die Cloud, die sich die Heizungs-Apps von
Bosch, Buderus und den anderen Marken der Gruppe teilen. Was funktioniert,
hängt von den Ressourcen ab, die das jeweilige Konto, Gateway, der Regler und
die Heizungsanlage bereitstellen.

| Status | Systeme |
|---|---|
| Im Einsatz | Viele Installationen mit Wärmepumpen und Gas-Brennwertkesseln; siehe [bestätigte Installationen](confirmed-installations.de.md) |
| Marken | Bosch, Buderus, IVT, Junkers, Nefit, Worcester, Vulcano und e.l.m. leblanc nutzen dieselben Gateways und dieselbe Cloud. Anmeldung mit dem Konto von MyBuderus (Buderus; in der Einrichtung **Buderus** wählen), HomeCom Easy (Bosch, Junkers, Nefit, Worcester, Vulcano, e.l.m. leblanc) oder IVT Anywhere II (IVT); für beide **Bosch** wählen. Im Einsatz mit Anlagen von Bosch und Buderus und mit einer Junkers Supraeco T (Cloud und lokaler Zugang). Lokaler Zugang: K40/K40RF-Gateways von Bosch, Buderus, IVT, Vulcano und Worcester, im Einsatz mit Bosch und Buderus; iCom-Gateways, im Einsatz mit Buderus und Junkers |
| Ausgelegt für | Anlagen mit einem Internetmodul MX300 oder MX400 oder einem Connect-Key K30 RF/K40 RF, die PointT als Gateways K30/K30RF oder K40/K40RF meldet |
| Gateways K21/K21RF (MX210/MX220) | Werden an ihrem gemeldeten Gerätetyp erkannt und in der Diagnose als eigene Gateway-Klasse gezeigt; sie nutzen die allgemeine Erkennung der Heizung über die Cloud |
| Optional, wenn gemeldet | Solar, Pool, Lüftung, Raumzonen, Raumgeräte, PV-Status (nur lesend; der PV-Wechselrichter wird in der App gekoppelt), Hybrid- und Tarifressourcen |
| Raumregler (RRC 2.0) | TC100.2: Werte und Bedienung der Zonen, Programme, vorübergehender Sollwert, Fenster-offen-Erkennung, eintägige Abwesenheit, Warmwasserbetriebsart, Boost, Abwesenheitsmodus und nächster Schaltpunkt bestätigt; Bearbeiten von Schaltpunkten, weitere Abwesenheiten und Warmwasser-Einstellungen, Heizkreis, Störungs- und Wartungssensoren, Energieverlauf und Einstellungen der Funkgeräte ungetestet. Nur Cloud, kein lokaler Zugang. Siehe [Raumregler](room-controllers.md) |
| Elektrische Durchlauferhitzer | Gemeldet mit dem Modellcode `ewi-dna-hpp`: Ein- und Auslauftemperatur, Wasserdurchfluss, die Temperaturtabelle der Anwendungen (Händewaschen, Duschen, Baden, Geschirrspülen), die Sicherheitstemperatur, Wasser- und Stromverbrauch, Leistung, Leistung in Prozent, Starts und Betriebsstunden werden über die allgemeine Erkennung zu Entitäten. Nur lesend, außer das Gateway meldet den Gerätetyp WDDW2: Dann gelten die Bedienelemente der WDDW2-Warmwasserbereiter, wo das Gerät einen Wert als schreibbar meldet (siehe [WDDW2-Typen](wddw2-types.md)). Erwartet, an einer echten Installation ungetestet |
| Weitere Gerätefamilien | Warmwasserbereiter Midea/RWH, Midea Climate Series, sieben Luftreiniger-Familien, Dry 4000i/6000i/8000i und Wallboxen (Bedienung erwartet, ungetestet); siehe [Gerätefamilien](device-support-plan.de.md) |
| Optionaler lokaler Zugang | K40/K40RF-Gateways mit Firmware 15.00.01 oder neuer, nur lesend über das lokale Netz neben dem Cloud-Zugang; nur die Heizungsanlage, keine Klimageräte, Wallboxen oder anderen Geräte des Kontos. Siehe [geprüfte Systeme](#geprüfte-systeme) |
| Lokaler Zugang für iCom-Gateways | KM200, KM100, KM50, IP inside, MB LAN 2/LANi und das IP-Modul von IVT/Bosch: Werte und Änderungen neben der Cloud oder ohne Cloud-Konto; eine Änderung nimmt den Weg der Werte, und der andere Weg übernimmt, wenn der erste nicht kann. Siehe [lokaler Zugang für iCom-Gateways](icom-local-access.de.md) |
| Nicht abgedeckt | Matter-Geräte, beliebige MQTT-Geräte und die Netzwerkverwaltung des Gateways |

Die weiteren Gerätefamilien nutzen eigene Adapter und unterstützte
Entitätstypen von Home Assistant. Welche Funktionen verfügbar sind, hängt von
der Erkennung, den gemeldeten Metadaten und der ausdrücklichen Geräteauswahl
ab.

Ein nicht aufgeführtes Modell kann trotzdem funktionieren, weil die Erkennung
sich nach den Fähigkeiten richtet. Ein aufgeführtes Gateway garantiert für sich
allein nicht, dass jede Entität und jedes Bedienelement verfügbar ist. Fehlende
Fähigkeiten werden einfach ausgelassen, ohne den Rest der Integration zu
beeinträchtigen.

Die Marken der Gruppe nutzen dieselben Gateways und dieselbe Cloud; ihre
Anlagen funktionieren daher wie die von Bosch und Buderus. Entscheidend für
die Einrichtung ist die App, in der die Anlage registriert ist, nicht das
Logo auf dem Gerät:

- MyBuderus (Buderus): **Buderus** wählen und mit der SingleKey ID dieser App
  anmelden.
- HomeCom Easy (Bosch, Junkers, Nefit, Worcester, Vulcano, e.l.m. leblanc)
  und IVT Anywhere II (IVT): **Bosch** wählen und mit der SingleKey ID dieser
  App anmelden.

Der lokale Zugang erkennt K40/K40RF-Gateways von Bosch, Buderus, IVT, Vulcano
und Worcester; den lokalen Zugang für iCom-Gateways beschreibt
[lokaler Zugang für iCom-Gateways](icom-local-access.de.md). Die
[bestätigten Installationen](confirmed-installations.de.md) führen die bisher
gemeldeten Anlagen auf, darunter Wärmepumpen und Kessel von Bosch und Buderus
und eine Junkers Supraeco T mit iCom-Gateway, über die Cloud und den lokalen
Zugang. Wenn du eine Anlage einer anderen Marke nutzt, teile sie bitte in
[Share your installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81).

Home Assistant zeigt ein eindeutig erkanntes Internetmodul MX300/MX400 als
Modell der Anlage. K30/K40 ist der Gateway-Typ, den PointT für diese Module
meldet; er bleibt in der Diagnose und in den Hardwaredaten des Gateways
sichtbar.

> [!IMPORTANT]
> Die PointT-Cloud-API ist keine öffentlich zugesicherte Schnittstelle.
> Änderungen auf der Cloud-Seite können die Integration beeinträchtigen. Halte
> die ursprüngliche App von Bosch oder Buderus für Inbetriebnahme und
> Servicearbeiten bereit.

## In der App erledigt, und bewusste Unterschiede

Einige Funktionen bleiben in der App von Bosch oder Buderus, und an einigen
Stellen arbeitet die Integration bewusst anders als die App. Jeder Punkt
verweist auf seine Einzelheiten.

**Bleibt in der App:**

- **Koppeln, Passwörter und Nutzungsbedingungen:** ein Gateway zum Konto
  hinzufügen, seine Passwörter festlegen und die Nutzungsbedingungen
  annehmen ([Einrichtung](setup.de.md#voraussetzungen)). Die Teilenummer, die
  die Cloud für das Gateway führt, wird als deaktivierter Diagnosesensor
  angezeigt ([Gateway und Anlage](entities.de.md#gateway-und-anlage)).
- **Funk-Raumgeräte eines K30/K40-Zonenreglers anlernen:** Dazu braucht es den
  Geräteschlüssel. Zonen anlegen und löschen, ihre Namen und Symbole, die Zone
  eines Funkgeräts und ein Funkgerät entfernen gehen in Home Assistant
  ([Zonenbedienung](zone-controls.md#namen-symbole-und-funkgeräte-der-zonen)).
- **Privates Passwort eines iCom-Gateways:** es festlegen oder ändern
  ([lokaler Zugang für iCom-Gateways](icom-local-access.de.md#nicht-enthalten)).
- **Ein Firmware-Update von selbst installieren:** Home Assistant zeigt ein
  angebotenes Update und installiert es nie von sich aus; eine deaktivierte
  Taste kann ein angebotenes Update starten, wenn du sie drückst
  ([Firmware-Update](entities.de.md#firmware-update)).
- **Einen Tarif wählen:** an iCom-Gateways in der App EasyRemote bzw. IVT
  Anywhere; an einer K30/K40 den variablen Tarif nach dem Abmelden wieder
  einrichten, in der App HomeCom Easy
  ([variabler Stromtarif](heating-controls.md#variabler-stromtarif)).
- **Heizsystemart eines Raumreglers:** Eine Änderung setzt die Einstellungen
  der Heizkurve zurück, deshalb wird sie nur in einem Dialog mit Bestätigung
  geändert, nie über eine Entität ([Heizkreis](room-controllers.md#heizkreis)).
- **Räume und Funkgeräte eines Raumreglers:** Räume anlegen und löschen (der
  Raumname lässt sich ändern), Funkgeräte koppeln und entfernen
  ([Erkennung und Werte](rrc-zones-and-schedules.md#discovery-und-lesewerte),
  [Funkgeräte](rrc-zones-and-schedules.md#funkgeräte)).
- **PV-Wechselrichter:** Die Verbindung zwischen dem Gateway und einem
  PV-Wechselrichter (seine Adresse und sein Port) wird in der App HomeCom Easy
  oder MyBuderus eingerichtet; die Integration liest nur die Werte des
  PV-Status.
- **Starten des EcoDesign-Exports eines Raumreglers**; sein Status und sein
  Koeffizient werden gezeigt
  ([Energieverlauf](room-controllers.md#energiehistorie)).
- **Währung des Strompreises einer Wallbox**
  ([Bedienelemente der Wallbox](pointt-wallboxes.md#bedienung-und-zusätzliche-anzeigen)).
- **Das Anlernfenster für Funkgeräte öffnen** (`/devices/inclusionTime`):
  Ein offenes Fenster lässt neue Funkgeräte in die Anlage, daher öffnet die
  Integration es nie ([sensible Diagnosewerte](entities.de.md#sensible-diagnosewerte)).
- **Weitere Cloud-Geräte teilen** mit anderen Konten und von anderen geteilte
  Geräte annehmen ([Einrichtung und Trennung](bacon-connection.md#deutsch)).
- **Freigaben für Fachbetriebe:** den Zugang eines Fachbetriebs erteilen,
  ablehnen oder entziehen; Home Assistant zeigt, ob der Fachmannzugang an
  oder aus ist ([Gateway und Anlage](entities.de.md#gateway-und-anlage)).

**Bewusste Unterschiede zur App:**

- **Jede Meldung wird aufgeführt**, mit ihrer Anzeigestufe, auch eine
  unterhalb der Stufe des Nutzers, und eine Störung auf einer anderen Stufe
  zählt trotzdem ([aktuelle Einträge und Verlauf](faults.de.md#aktuelle-einträge-und-verlaufseinträge)).
- **Warmwasser eines Raumreglers:** Jede Warmwasser-Entität folgt den
  Kennzeichen ihres eigenen Werts; das gemeldete Warmwassersystem blendet
  nichts aus ([Warmwasser](room-controllers.md#warmwasser)).
- **Programmnamen an iCom-Gateways** werden nicht zum Ändern angeboten; auch
  HomeCom Easy und MyBuderus bieten das nicht an. An K30/K40-Gateways schon
  ([Programmnamen](heating-controls.md#programmnamen)).
- **Urlaubszeiten ohne Kreise:** Die Integration ergänzt keine Betriebsarten
  oder Kreise, die das Gateway nicht gemeldet hat
  ([Urlaubszeiten](holiday-periods.de.md#grenzen-und-fehlersuche)).
- **Aktuelle Stufe eines Zeitprogramms:** ermittelt aus der Uhr von Home
  Assistant in der Zeitzone des Gateways, nicht aus der eigenen Uhr des
  Gateways ([Heizkreise](entities.de.md#heizkreise)).
- **Tage der Aufzeichnungen:** Welcher Tag der aktuelle ist, richtet sich nach
  Uhr und Zeitzone von Home Assistant ([Aufzeichnungen](recordings.de.md#grenzen)).
- **Keine Bewertung des Feuchtekomforts** an Raumreglern
  ([System, Störungen und Wartung](room-controllers.md#system-störungen-und-wartung)).
- **Keine aus der Heizwoche abgeleitete Warmwasserwoche** an Raumreglern
  ([Warmwasser-Wochenprogramm](rrc-zones-and-schedules.md#warmwasser-wochenprogramm)).
- **Kein fester CO2-Faktor je Wärmequelle**
  ([Starts pro Tag und CO2](entities.de.md#starts-pro-tag-und-co2-mit-den-bordmitteln-von-home-assistant)).
- **Starts und Laufzeiten** werden alle 15 Minuten gelesen (30 im
  cloudschonenden Profil), und zwar dauernd; die App frischt sie jede Minute
  auf, aber nur, solange ihre Ansicht offen ist
  ([normale Abfrage](request-behavior.md#kurz-erklärt)).
- **Raum- und Geräteliste** des Gateways werden stündlich gelesen: Neue Räume
  oder Funkgeräte können bis zu einer Stunde später erscheinen als in der App
  ([normale Abfrage](request-behavior.md#kurz-erklärt)).
- **iCom-Gateways werden dauernd gelesen**, Livewerte frühestens alle zwei
  Minuten; die App liest alle 15 Sekunden, aber nur, solange ihre Seite
  angezeigt wird ([schonender Zugriff](icom-local-access.de.md#schonender-zugriff)).
- **Keine Sperre während eines Urlaubs oder Extra-Warmwassers:** Die
  Bedienelemente bleiben nutzbar; eine Änderung kann erst nach dem Urlaub
  wirken ([Urlaubszeiten](holiday-periods.de.md#grenzen-und-fehlersuche)).
- **Urlaube mit einem HMI800 HP Light** ändern nur den Zeitraum, die
  vorsichtigste Form, wo sich die Apps unterscheiden
  ([ältere Urlaubsformate](legacy-holidays.md#regeln-aus-der-komponentenliste-erwartet-ungetestet)).
- **Flüstermodus in Deutschland, Österreich, der Schweiz und Luxemburg:** Die
  App blendet ihn dort aus; die Integration bietet ihn überall an, wo das
  Gateway ihn meldet ([Flüstermodus](heating-controls.md#flüstermodus-leiser-betrieb-und-pool)).

## Geprüfte Systeme

| System | Gateway-Firmware | Zugang | Nachweis |
| --- | --- | --- | --- |
| Wärmepumpen-Gateway K40 (`K40RF_v1`) | 15.00.01 | Cloud und lokal | anonymisierter Cloud-Mitschnitt `tests/fixtures/contracts/captures/k40-cloud-2026-11-05.json`, Praxisprüfungen an einer echten Installation |
| Raumregler TC100.2 (RRC 2.0) | 05.04.00 | nur Cloud, kein lokaler Zugang | Werte der Zonen, Hand-/Programmbetrieb und manueller Sollwert von einem Nutzer bestätigt (Issue 113); Programmauswahl, vorübergehender Sollwert mit seiner Taste zum Aufheben, Vorziehen des nächsten Schaltpunkts, Fenster-offen-Erkennung einer Zone, eine eintägige Abwesenheit, Warmwasserbetriebsart, Boost und Abwesenheitsmodus vom selben Nutzer bestätigt, und die Funkgeräte mit Batterie- und Ventilzustand sehen richtig aus (Issue 122); die übrigen Funktionen des Raumreglers erwartet, ungetestet, siehe [Raumregler](room-controllers.md) |
| Raumregler CT200 (RRC 2.0) | – | nur Cloud, kein lokaler Zugang | synthetische Testdaten `tests/fixtures/contracts/rrc/ct200-shapes.json`; noch kein Bericht einer Installation |

Raumregler der Plattform RRC 2.0 haben keinen lokalen Zugang: Für sie ist
keine lokale Schnittstelle dokumentiert, und ihre App verbindet sich nur über
die Cloud. [Raumregler](room-controllers.md) führt jede Funktion auf, mit dem,
was bestätigt und was erwartet, aber ungetestet ist; die Einzelheiten der
Erkennung stehen unter
[Raumregler der Plattform RRC 2.0](rrc-zones-and-schedules.md#raumregler-der-plattform-rrc-20).

### Lokaler Zugang: an einer echten Anlage geprüft und dort nicht prüfbar

In der Praxis an einer echten Installation geprüft (Gateway K40, Firmware
15.00.01):

- Suche im Netzwerk, Hinzufügen des lokalen Zugangs mit einem vorhandenen
  Token, Abgleich der Identität mit der Cloud;
- regelmäßiges Lesen von etwa 180 lokalen Ressourcen, einschließlich der
  Signalliste, mit laufender Cloud und mit zur Laufzeit ausgeschaltetem
  Cloud-Zugang;
- lokale Werte für gepaarte Entitäten, rein lokale Sensoren, die lokale
  Fehlerliste als zweite Störungsquelle (ohne aktive Störung) und
  Diagnosedaten ohne Zugangsdaten oder Netzwerkdaten.

Dort nicht prüfbar, daher nur durch Tests abgedeckt:

- weitere Heizkreise, Solar, Lüftung und Raumzonen über den lokalen Zugang,
  Funkgeräte und ihre Zuordnung zu Zonen, Tausch von Modul oder Gateway;
- Anmeldung mit den auf dem Gerät aufgedruckten Angaben (das legt ein neues
  Token auf dem Gateway an), ein echter Zertifikatswechsel, Entfernen und
  erneutes Hinzufügen des lokalen Zugangs;
- ein Start, der eine neue Cloud-Anmeldung braucht, echte Netzwerk- und
  Zertifikatsfehler, Langzeitstabilität, andere Marken und Firmware-Versionen;
- dieselbe Störung, von beiden Quellen gemeldet (bisher trat keine Störung
  auf).

Der lokale Zugang umfasst nur die Heizungs- und Lüftungsanlage des Gateways.
Klimageräte, Wallboxen und andere Geräte desselben Kontos haben darüber keinen
lokalen Zugang. Nur das Gateway K40 hat eine dokumentierte lokale
Schnittstelle, und die Integration nutzt sie nur zum Lesen; iCom-Gateways
haben einen eigenen lokalen Zugang (siehe
[lokaler Zugang für iCom-Gateways](icom-local-access.de.md)). Alle anderen
Gerätefamilien sind über die Cloud angebunden. Je nach Modell enthalten die
lokalen Energiewerte die Verbrauchsanteile (Verdichter, Zuheizer, Strom)
womöglich nicht; diese kommen dann nur aus der Cloud, und daraus berechnete
Werte zeigen ohne sie nichts.

Weitere Systeme stehen in den [Gerätefamilien](device-support-plan.de.md),
mit dem, was sie anzeigen und bedienen. Eine dokumentierte
Spezifikationsversion, eine Firmware-Version und ein geprüftes Gerät sind
getrennte Tatsachen; das eine folgt nicht aus dem anderen.
