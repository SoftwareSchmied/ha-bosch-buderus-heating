# Roadmap

## Veröffentlichte Versionen

Seit 2026-12-07 ist **0.9.4 Stable/Latest**. Das [CHANGELOG](../CHANGELOG.md)
führt auf, was jede Version enthält. 0.9.4 liest eine iCom-Anlage vollständig
über ihren lokalen Zugang, wenn der Cloud-Zugang ausgeschaltet ist, rechnet
die Abtauungen aus der Energie abgeschlossener Monate heraus, ergänzt die
Heizkurve, den Raumeinfluss und die Regelungsart eines Heizkreises als
Einstellungen und senkt die CPU-Last des lokalen Zugangs einer K30/K40. 0.9.3
(2026-11-30) brachte den lokalen Zugang für iCom-Gateways, auch ohne
Cloud-Konto, gab Entitäten die Entitäts-IDs ihrer aktuellen Namen, aktivierte
Bedienelemente für den Alltag standardmäßig und ergänzte weitere Funktionen
für Raumregler, Hybridanlagen, Warmwasser und Urlaub. 0.9.2 (2026-11-19)
brachte berechnete Werte, die eigenen Aufzeichnungen der Wärmepumpe und
Bedienelemente für weitere Gerätefamilien. 0.9.1 (2026-11-14) behob die
Cloud-Anmeldung von 0.9.0
([#127](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/127));
seitdem zeigt und widerruft die Integration alte Tokens an einem lokalen
Gateway, folgt einem Gateway an eine neue Adresse und benennt die Modelle der
Wärmeerzeuger. 0.9.0 bringt den lokalen Zugang zu K40/K40RF-Gateways, den
Betrieb ohne Cloud, die Raumregler der Plattform RRC 2.0, den Editor für
Wochenprogramme und die Firmware-Entität; das [CHANGELOG](../CHANGELOG.md)
führt auf, was an echten Geräten bestätigt wurde. Der folgende Text beschreibt
die Linie 0.8, die die Grundlage dieser Funktionen bleibt.

Am 2026-11-02 wurde **0.8.3 Stable/Latest**; sie enthält die Arbeit aus allen
Betas von 0.8.2 sowie die kompatiblen Wartungsupdates und die Änderungen an
der Anmeldeanleitung. Sie behebt Plattform-Importe unter Home Assistant
2026.9.2, enthält kompatible Wartungsupdates aus den PRs #97 bis #99 und
übernimmt die nur lesenden Zeitprogramme für Heizung und Warmwasser aus
**0.8.3-beta.1**.
Die neuen Sensoren sind standardmäßig deaktiviert. ReuDa hat die angezeigten
Stufen und Schaltpunkte mit MyBuderus abgeglichen und mehrere Übergänge von
Heizung und Warmwasser an einer WLW186i mit MX400 geprüft. Issue #95 wurde am
2026-11-01 geschlossen.
Die bestehenden Bedienfunktionen bleiben Teil von 0.8.2.
Der [Projektstand](specification-status.de.md) trennt die Ergebnisse der
Versionen von der verbleibenden Entwicklungsarbeit. Die veröffentlichte
Grundlage unterstützt PointT-Anlagen von Bosch und Buderus und umfasst:

- markenbezogene Autorisierung mit SingleKey ID, serialisierte Token-Rotation,
  erneute Anmeldung und Auswahl eines oder mehrerer Gateways;
- begrenzte dynamische Erkennung und einen kleinen Katalog bekannter
  optionaler Pfade;
- gruppierte Sammelabfragen, Umgang mit Teilergebnissen, Pausen für fehlende
  Fähigkeiten, begrenzte Wartezeiten nach Anfragegrenzen und einen
  Schutzschalter je Gateway;
- dynamische Entitäten für Heizkreise, Warmwasser, Wärmeerzeuger, Energie,
  Diagnose und Bedienung, ohne `hc1`, `dhw1` oder `hs1` vorauszusetzen;
- aktive Störungen und Meldungen mit Ereignissen für Auftreten und Ende,
  angepasster Abfrage, Entfernen von Doppelten und datenschutzgerechter
  Diagnose;
- direkte EMON-Zähler und einen abgesicherten berechneten Gesamtwert der
  Umweltenergie;
- geprüfte Bedienelemente mit einem PUT, gestaffeltem Rücklesen und ohne
  automatische Wiederholung des Schreibens;
- verständliche Zustände für Heizen, Kühlen, Warmwasser, Verdichter,
  Zuheizer und Saisonoptimierung auf Englisch und Deutsch;
- stabiles Anlegen von Entitäten bei bekannten leeren oder unvollständigen
  Startdaten;
- optionale Erkennung von Urlaub mit einem eigenen Binärsensor für den aktiven
  Zustand, einem Zeitstempel-Sensor für den nächsten Zeitraum und einem
  Kalender mit mehreren Zeiträumen, dessen Anlegen, Bearbeiten und Löschen
  durch die aktuellen Fähigkeiten von PointT und ein verpflichtendes Rücklesen
  abgesichert sind;
- datenschutzgerechte Diagnose des Urlaubs ohne Daten, Namen oder rohe
  Inhalte.

Das erste physische Vertragsprofil ist eine Buderus-Wärmepumpe mit einem
Gateway K40. Die Integration ist für kompatible Installationen mit MX300,
MX400, K30/K30RF und K40/K40RF ausgelegt, die Unterstützung hängt aber immer
von den Fähigkeiten ab, die das einzelne PointT-Gateway bereitstellt.

Stable 0.8.2 enthält die Warmwasserbereiter Midea/RWH, Midea Climate Series,
sieben Luftreiniger-Familien, Dry 4000i/6000i/8000i, nur lesende
PointT-Wallboxen, die Zonenbedienung, das Bearbeiten vorhandener Punkte von
RRC-Wochenprogrammen und weitere Urlaubsformate, eingeführt mit Beta.6. Diese
neuen Familien brauchen noch eine Bestätigung an echten Geräten.
Der Verbrauchsverlauf kam später: Aufzeichnungen der Anlage, der
Wasserverbrauch eines Enthärters, der Verlauf der Wallbox und das
Regenerationsprotokoll eines Enthärters (0.9.3-beta.7).

## Neu in Beta.7

Beta.7 enthält die Änderungen aus den PRs #85, #86 und #87:
den [Bedienungsdialog und die PointT-Klimaentitäten](heating-controls.md),
[Korrekturen an der Verbindungswiederherstellung](connection-recovery.md) und
[natives PointT-Warmwasser](pointt-hot-water.md). Sie bauen in dieser
Reihenfolge aufeinander auf. Sie behalten das bestehende Anlagengerät, die
Entitäts-IDs und die Anpassungen der Nutzer. Der Dialog arbeitet mit
Entwürfen; native und einzelne Bedienelemente schreiben sofort mit
Bestätigung.

Ich habe die Rundläufe für den manuellen Heiz-Sollwert und die
Warmwasserbetriebsart in Home Assistant und MyBuderus an einer echten
Buderus-Anlage bestätigt und danach die ursprünglichen Einstellungen
wiederhergestellt. Das bestätigt diese Vorgänge an dieser Anlage. Es ersetzt
keine Tests an anderen Geräten oder bei echten Verbindungsausfällen.

Installiere Stable 0.8.3 über HACS, starte Home Assistant neu und lade den
Browser neu, um diese Bedienelemente und den Anzeigenamen Home Comfort zu
erhalten.

## Einfachere Anmeldung in einer späteren Beta

Ich untersuche eine optionale lokale Anmeldehilfe, möglicherweise als App für
Home Assistant. Sie soll es überflüssig machen, die App-Rückleitung aus der
Konsole des Browsers zu kopieren. Die aktuelle OAuth-Anwendung lehnt direkte
Rückleitungsadressen zu Home Assistant ab. Geprüft ist nur ein anonymer
Machbarkeitsnachweis als Browsererweiterung; eine vollständige Anmeldung über
eine App für Home Assistant muss noch umgesetzt und getestet werden. Stable
0.8.2 enthält keine Hilfe und kein neues Anmeldeverfahren.
Die Einrichtungsanleitung beschreibt jetzt, wie die Meldungen der
Chrome-Konsole erhalten bleiben und wie man einer fehlenden
Weiterleitungsadresse nachgeht; das bestätigt nicht das Ergebnis von Issue
#49.

## Nächste Schritte für mehr Robustheit

1. Anonymisierte Inventare und Vertrags-Testdaten von weiteren
   Installationsprofilen sammeln.
2. Nach der Auslieferung einen 30-Tage-Test durchführen, der Token-Rotation,
   Cloud-Ausfälle, Anfragegrenzen, die gemessene Anfragelast und das Verhalten
   bei der Wiederherstellung abdeckt.
3. Markenauftritt und Verhalten von Bosch an einer echten Bosch-Installation
   bestätigen.
4. Installationen mit mehreren Heizkreisen, Warmwasserkreisen und
   Wärmeerzeugern testen.
5. Jedes freigegebene Bedienelement einzeln an echten Geräten prüfen und die
   Nachweise für Schreiben und Rücklesen aufbewahren.
6. Die Testdaten für Meldungen um Warnungen, Wartung, kritische Meldungen,
   Gerätefehler und gleichzeitige Meldungen mehrerer Quellen erweitern.

## Geplante Funktionsmodule

Funktionen kommen nur hinzu, wenn ihre Pfade, Schemas, Bedeutung und
Cloud-Kosten verstanden sind. Nicht unterstützte Pfade müssen fehlen, statt
nicht funktionierende Entitäten zu erzeugen.

1. Den umfassenden optionalen, nur lesenden Katalog an weiteren
   Installationen weiter prüfen. Die Erkennung umfasst jetzt Angaben zu
   Hybrid und Bivalenz, Flüster- und Leisemodi, Leistungsbegrenzung, Boost,
   vorübergehende Sollwerte, Kühlgrenzen, Werte der Frischwasserstation,
   Solar, Pool, Lüftung, Raumgeräte, Zonen, PV-Status und die Ressourcen des
   variablen Tarifs am Gateway. Nicht unterstützte Pfade werden nach der
   ersten Prüfung verworfen. Flüstermodus, Betriebsart des Zuheizers und
   maximale Vorlauftemperatur gibt es zusätzlich als streng an die
   Fähigkeiten gebundene Bedienelemente.
2. Tarifangebote und Preise aus dem getrennten Shared-Energy-Dienst. Das ist
   etwas anderes als der Zustand des variablen Tarifs, den das Gateway schon
   liefert, und als die optimierten Stunden einer iCom-Wärmepumpe, die seit
   0.9.3-beta.7 gelesen werden.
3. Optionale Ressourcen von verstandenen Diagnosewerten zu normalen Entitäten
   machen, sobald ihre Schemas und ihre Bedeutung an echten Installationen
   bestätigt sind.
4. Weitere Schemas von Zeitprogrammen, neue Programme und neue Schaltpunkte
   erst, wenn ihre Verträge und sichere Rundläufe geprüft sind. Das Bearbeiten
   vorhandener Punkte unterstützter RRC-Wochenprogramme ist schon in Beta.6
   enthalten.

Der Verbrauchsverlauf ist enthalten: Aufzeichnungen der Anlage mit ihrem
Import in die Statistik, der Wasserverbrauch und das Regenerationsprotokoll
eines Enthärters und der Verlauf der Wallbox. Bedienelemente der Wallbox
(Start, Pause, Ladestrom, Boost, Lademodus, Solar-, Überlast- und
Preiseinstellungen) folgen in 0.9.2-beta.2, erwartet, aber an einer echten
Wallbox ungetestet; Zugangskontrolle, RFID, Ladeprotokolle und Energieverlauf
bleiben ausgeschlossen. Erkannte Midea-Klimageräte sind schon in Beta.6
enthalten.
Netzwerkkonfiguration des Gateways, Koppeln von Geräten, Zurücksetzen auf
Werkseinstellungen, rohe EMS-Befehle, Entfernen des Gateways und
Benutzerverwaltung bleiben ausgeschlossen.

## Optionales lokales Backend

Ein mögliches lokales Bus- oder Modbus-Backend könnte dasselbe semantische
Fähigkeitsmodell umsetzen. Es wäre ein eigener Übertragungsweg mit eigenen
Testdaten und darf nicht als lokaler Zugang zu MX300/MX400 beschrieben
werden.

## Offizielle Veröffentlichung in HACS

Die Integration wurde am 2026-10-20 über
[hacs/default#10040](https://github.com/hacs/default/pull/10040) in den
Standardkatalog von HACS aufgenommen. Ich habe die
[Installationsanleitung](setup.md#install-boschbuderus-home-comfort) für die
direkte Suche und Installation in HACS aktualisiert. Danke an die
Maintainer von HACS für die Prüfung und Aufnahme.

## Freigabekriterien für 1.0

- [ ] Mindestens drei verschiedene Installationsprofile.
- [ ] Erfolgreiche Tests an echten Geräten mit den Marken Bosch und Buderus.
- [ ] MX300 und mindestens ein Profil mit K30/K40/MX400.
- [ ] Ein 30-Tage-Lauf ohne Kaskaden von Anfragegrenzen.
- [ ] Gemessene Anfragelast an die Cloud dokumentiert.
- [ ] Echte Tests der erneuten Anmeldung und des Rückfalls von Sammel- auf
  Einzelabfragen.
- [ ] Nachweise für Schreiben und Rücklesen an echten Geräten für jedes
  freigegebene Bedienelement.
- [ ] Keine bekannten stillen Schreibfehler oder unbehandelten Werte von
  Aufzählungen.
- [x] Datenschutzgerecht geschwärzte Diagnosedaten von Home Assistant.
- [x] Mindestens 95 Prozent automatisierte Testabdeckung.
- [x] Prüfungen von HACS und hassfest im Repository bestanden.
- [x] Offizielle Prüfung für den HACS-Katalog am 2026-10-20 abgeschlossen.
- [ ] Vollständige Dokumentation zu Installation, Entfernen, Datenschutz,
  Fehlersuche und Migration.
- [ ] Migrationstests für Konfigurationseinträge und eindeutige IDs.
