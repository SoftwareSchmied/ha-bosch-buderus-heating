# Stand der Projektspezifikation

Dieses Dokument verfolgt die schrittweise Umsetzung der extern gespeicherten
Projektspezifikation. Die Spezifikation selbst ist bewusst nicht Teil dieses
Repositorys. Der Stand gibt umgesetzten und geprüften Code wieder, nicht nur
eine geplante Architektur.

Stand vom **2026-12-07**. Die aktuelle stabile Version, ihre lokal getesteten
Bedienelemente und die verbleibende Arbeit stehen unten.

Seit 2026-12-07 ist **0.9.4 die aktuelle stabile Version.** Sie fasst die
Vorabversionen von 0.9.4 ab dem 2026-12-02 zusammen. Was jede Version und
Vorabversion enthält und was an echten Geräten getestet wurde, steht im
[CHANGELOG](../CHANGELOG.md); die bisher gemeldeten Installationen stehen
unter [bestätigte Installationen](confirmed-installations.de.md).

0.9.3 (2026-11-30) brachte den lokalen Zugang für iCom-Gateways, auch ohne
Cloud-Konto, und gab Entitäten die Entitäts-IDs ihrer aktuellen Namen.
0.9.2 (2026-11-19) brachte berechnete Werte, die eigenen Aufzeichnungen der
Wärmepumpe und Bedienelemente für weitere Gerätefamilien. 0.9.1 (2026-11-14)
behob die Cloud-Anmeldung von 0.9.0
([#127](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/127))
und verbesserte den lokalen Zugang. 0.9.0 schloss die Vorabversionen von 0.9.0
ab dem 2026-11-08 ab und brachte den lokalen Zugang und die Unterstützung der
Raumregler. Die folgenden Abschnitte beschreiben die Linie 0.8, sofern sie
nichts anderes sagen.

## Vorherige stabile Version: 0.8.3

Ich habe Plattform-Importe behoben, die den Start unter Home Assistant
2026.9.2 verhinderten. Diese Version enthält außerdem kompatible
Abhängigkeitsupdates aus den PRs #97, #98 und #99 und die nur lesenden
Zeitprogramm-Sensoren für Heizung und Warmwasser aus #96. Ich habe die
Behandlung der Zeitzonen, die Timer bei Zeitumstellung, den Erhalt von
Entitäten nach ungültigen Daten und die Aktualisierung der verfügbaren
Stufenschlüssel korrigiert. Die Sensoren sind standardmäßig deaktiviert und
zeigen die geplante Stufe, nicht die tatsächliche Betriebsart des Reglers. Die
neue Funktion schreibt nichts an die Anlage.

ReuDa hat Aufbau, angezeigte Stufen und Schaltpunkte an einer WLW186i mit
MX400 mit MyBuderus abgeglichen. Der Bericht von ReuDa vom 2026-11-01
bestätigt außerdem pünktliche Übergänge an mehreren Schaltpunkten von Heizung
und Warmwasser. Issue #95 ist geschlossen. Dieser Praxisbericht gilt für diese
Installation; das Verhalten bei Zeitumstellung bleibt durch automatisierte
Tests abgedeckt. Siehe die
[Prüfung der Version](release.md#083-verification). Alle bisher gemeldeten
Installationen stehen unter
[bestätigte Installationen](confirmed-installations.de.md).

## Vorherige stabile Version: 0.8.2

**0.8.2** brachte die Gerätefamilien, native Entitätstypen von Home Assistant
und die Arbeit an Verbindung, Erkennung, Aktualität und Umrechnung aus
Beta.6, dazu die PointT-Bedienelemente und die Korrekturen der Anmeldung aus
Beta.7. Außerdem habe ich die kompatiblen Wartungsupdates aus den PRs #90, #91
und #92 und die Anmeldeanleitung aus #93 aufgenommen. Vor dem Update von
0.8.1 empfehle ich eine vollständige Sicherung. Die unten genannten noch
ausstehenden Prüfungen an echten Geräten bleiben offen.

Die [Prüfung der Version](release.md#082-verification) hält die Prüfungen am
endgültigen stabilen Paket fest. Die früheren Prüfungen von Beta.7 und die
tatsächlichen Tests an der Anlage stehen unten. Die Diagnose behält Schema 27.
Automatisierte Ergebnisse belegen nicht das Verhalten an echten Geräten.

<a id="unreleased-development-since-beta6"></a>

## Neu in Beta.7

Beta.7 enthält die folgende Arbeit aus den PRs #85 bis #87:

- [Heizungsbedienung](heating-controls.md): ein Dialog **Anlage bedienen** mit
  Reitern, Übernehmen/Verwerfen, dauerhaft sichtbare weitere Einstellungen und
  Escape, auch nach Aktualisierungen des Formulars. Die Geräteseite nutzt
  Eingabefelder und PointT-Klimaentitäten.
- [PointT-Warmwasser](pointt-hot-water.md): eine gemeinsame Entität aus
  gemessener Temperatur, aktivem Ziel und Betriebsart am bestehenden
  Anlagengerät. Das aktive Ziel ist nur lesbar; die getrennten
  Starttemperaturen behalten ihre eigenen Bedienelemente.
- [Verbindungswiederherstellung](connection-recovery.md): Die gemeinsame
  Token-Erneuerung übersteht abgebrochene Aufrufer und Neuladen, abgelehnte
  Refresh-Tokens werden nicht wiederholt gesendet, und Anfragegrenzen bei
  OAuth nutzen die bestehende Pause des Kontos.

Die gemeinsamen Prüfungen der Version bestanden **3.190 automatisierte Fälle
mit 96,78 % kombinierter Anweisungs- und Zweigabdeckung**, die
JavaScript-Prüfungen und beide vollständigen Browsertests mit Home Assistant.
Alle Prüfungen auf GitHub bestanden. Die Zahl der Tests enthält
parametrisierte Fälle. Die vorherige Version Beta.6 bestand 3.036 Fälle mit
96,83 % Abdeckung; diese Zahlen bleiben ein eigener früherer Prüfstand.

Der Entwicklungsstand wurde an einer echten Buderus-Anlage mit Home Assistant
2026.10.3 installiert. Am 2026-10-24 wurden 19,0 auf 18,5 auf 19,0 °C über den
Bedienungsdialog und die native Klimaentität sowie Warmwasser Auto auf Aus auf
Auto über die native Warmwasser-Entität bestätigt. Beide Richtungen wurden in
MyBuderus geprüft, und alle geänderten Einstellungen wurden wiederhergestellt.
Alle 135 bisherigen Entitäten behielten ihre IDs und Einstellungen der Nutzer;
eine neue PointT-Warmwasser-Entität kam hinzu. Die regelmäßige Abfrage stellte
ihr angezeigtes aktives Ziel nach dem Wechsel der Betriebsart wieder her.

Das bestätigt diese Vorgänge an dieser Installation. Es bestätigt weder andere
Geräte noch jede Betriebsart, die Wiederherstellung nach echten Ausfällen oder
die Langzeitstabilität. Issue #49 und die Praxisprüfungen der WE800i in Issue
#60 behalten ihren eigenen Umfang.

## Grundlage aus Beta.6

- Ich habe native [Warmwasserbereiter](bacon-water-heaters.md) für
  Midea/RWH, [Klimaentitäten](bacon-air-conditioners.md) für die Midea Climate
  Series, [Lüfter](bacon-air-purifiers.md) für sieben Luftreiniger-Familien
  und [Luftentfeuchter](bacon-dehumidifiers.md) für Dry 4000i/6000i/8000i
  ergänzt.
- Ich habe acht [nur lesende Wallbox-Sensoren](pointt-wallboxes.md), eine
  eigene Verbindung für weitere Cloud-Geräte, die Zonenbedienung und das
  Bearbeiten vorhandener RRC-Wochenprogramme ergänzt. Der Urlaub von ICOM und
  der Urlaubsmodus von WDDW2 nutzen ihre eigenen Geräteverträge.
- Ich habe P16 mit 132 Umrechnungsregeln und 250 eingeordneten numerischen
  Kandidaten abgeschlossen. Die [Prüfung der Umrechnungen](conversion-audit.md)
  behält ihren ursprünglichen Prüfstand; die
  [nachfolgenden Korrekturen](corrected-values.md) dokumentieren die letzten
  Korrekturen aus der Prüfung und ihre Validierung.
- Ich habe ein Gerät je bestehendem PointT-Heizungsgateway beibehalten.
  Getrennte Cloud-Geräte und Wallboxen behalten ihre eigene Identität. Siehe
  [Darstellung der Geräte](device-presentation.md).
- Der Verbrauchsverlauf ist Teil der Integration: Aufzeichnungen der Anlage
  (siehe [Aufzeichnungen](recordings.de.md)), der Wasserverbrauch eines
  Enthärters und der Verlauf der Wallbox; das Regenerationsprotokoll eines
  Enthärters wird für einen deaktivierten Sensor gelesen (erwartet,
  ungetestet).

Prüfungen der neuen Familien an echten Geräten, der Wiederverbindung und
echter Wirkungen beim Schreiben stehen aus. Bedienelemente der Wallbox,
weitere Geräteaktionen und neue Punkte in RRC-Zeitprogrammen liegen außerhalb
des umgesetzten Umfangs. Die Bedienelemente der WE800i bleiben standardmäßig
deaktiviert, bis Issue #60 sie bestätigt. Die unterstützten Familien stehen
unter [Gerätefamilien](device-support-plan.de.md).

## Akzeptierte Abweichungen

- Energiedaten werden alle 5 Minuten statt alle 10 Minuten gelesen.
- Statische Werte werden nur bei der Erkennung gelesen und nicht erneut nach
  24 Stunden.

Beide Abweichungen sind für dieses Projekt akzeptiert. Was in der App von
Bosch oder Buderus bleibt und wo die Integration bewusst anders arbeitet als
die App, steht unter
[Unterstützte Systeme](compatibility.de.md#in-der-app-erledigt-und-bewusste-unterschiede).

## Stand nach Bereichen

| Bereich | Stand | Wichtigste verbleibende Arbeit |
|---|---|---|
| Repository, Paketstruktur und CI | umgesetzt | Das Vorschau-ZIP ist reproduzierbar und wurde isoliert importiert; HACS und hassfest laufen vor der Veröffentlichung auch im Release-Workflow |
| Aufnahme in den Standardkatalog von HACS | abgeschlossen | Am 2026-10-20 über [hacs/default#10040](https://github.com/hacs/default/pull/10040) aufgenommen; die Installation ist direkt über die Suche in HACS möglich und ab Home Assistant 2026.11 über den Marketplace, der denselben Katalog nutzt |
| OAuth/PKCE und Token-Rotation | umgesetzt, Korrekturen am Lebenszyklus in Beta.7 | Tests an einer echten Bosch-Anlage, der erneuten Anmeldung und im Dauerbetrieb; siehe [Verbindungswiederherstellung](connection-recovery.md) |
| Dynamische Erkennung | umgesetzt | Neukonfiguration und an Fähigkeiten gebundene Prüfungen des Firmware-Schemas sind verfügbar; weitere echte Installationen beobachten |
| Abfrage und Teilausfälle | größtenteils umgesetzt | Standard- und cloudschonendes Profil sind verfügbar; zufällige Streuung je Gateway bleibt offen |
| Fehlende Fähigkeiten | umgesetzt | Aktive Pausen erscheinen zusammengefasst in der Diagnose |
| Zustands- und Verfügbarkeitsmodell | umgesetzt | Geschwärzte Diagnose ist verfügbar |
| Nur lesende Entitäten | an einer K40 umgesetzt | Reifegrade und Standardaktivierung sind umgesetzt; weitere Installationsprofile bleiben offen |
| Störungen und Meldungen | an einer K40 umgesetzt | Die aktive Störung 6249 ist geprüft; Varianten für Warnung, Wartung, kritisch, Verlauf und optionale Komponentenressourcen brauchen weitere echte Installationen |
| Energie | größtenteils umgesetzt | Direkte Zähler, berechnete Umweltenergie und Erkennung von Rücksetzungen sind umgesetzt; der Langzeittest bleibt offen |
| Diagnose und Export für den Support | umgesetzt | Verständliche Erfolgszähler für HTTP und Fähigkeiten sind verfügbar; weitere echte Supportfälle beobachten |
| Neukonfiguration und Reparaturen | umgesetzt | Auswahl der Gateways, Wechsel der Marke, erneute Erkennung, Abfrageprofile, Reparatur bei Anfragegrenzen und Reparatur des Firmware-Schemas sind verfügbar |
| Schreibdienst und Bedienelemente | größtenteils umgesetzt | Sichere Bedienelemente werden dynamisch freigegeben und wurden an einer echten Installation stichprobenartig getestet; weitere Installationsprofile bleiben offen |
| Bedienungsdialog für den Alltag und gemeinsame PointT-Entitäten | in Beta.7 enthalten; ausgewählte Vorgänge an einer echten Buderus-Anlage bestätigt | Weitere Betriebsarten, Kreise und Installationen; siehe [Heizungsbedienung](heating-controls.md) und [PointT-Warmwasser](pointt-hot-water.md) |
| Entwickler-CLI | größtenteils umgesetzt | Der Export anonymisierter Inventare aus Diagnosedaten von Home Assistant ist verfügbar; eine automatische Erzeugung von Vertrags-Testdaten kann bei Bedarf folgen |
| Vorschau-Freigabe 0.1.0 | umgesetzt und veröffentlicht | Praxisprüfung fortsetzen |
| Freigabe 1.0 | offen | Mehrere Profile, Bosch, Dauertest und weitere echte Schreibtests |

## Nächste Prioritäten

1. Rückmeldungen aus der Praxis zu den Bedienelementen und den Korrekturen der
   Verbindung in 0.8.2 sammeln. Eine einfachere Anmeldehilfe bleibt eine
   eigene Untersuchung für eine spätere Beta.
2. Weitere echte Installationsprofile von Bosch und Buderus und anonymisierte
   Inventare.
3. Ein Dauertest nach der Auslieferung, einschließlich Token-Rotation,
   Cloud-Ausfällen und Anfragegrenzen.
