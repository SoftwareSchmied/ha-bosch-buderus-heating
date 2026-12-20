# Roadmap

## Aktuelle Version

Seit 2026-12-21 ist **0.9.5 die aktuelle stabile Version**. Das
[CHANGELOG](../CHANGELOG.md) führt auf, was jede Version enthält und was an
echten Anlagen getestet wurde; unter
[bestätigte Installationen](confirmed-installations.de.md) stehen die
Anlagen, die Besitzer gemeldet haben.

Die Linie 0.9 bisher:

- **0.9.5** (2026-12-21) liest den lokalen Zugang einer K40/MX400 in zwei
  Spuren, kann bis zu zehn gewählte Werte alle 10 Sekunden lesen und erholt
  sich nach Pausen über eine schwache Verbindung ruhiger, lässt jedes
  Einstellungsformular unter **Konfigurieren** ohne Speichern einen Schritt
  zurückgehen, benennt viele weitere Werte von K30/K40- und iCom-Gateways und
  liest Klimageräte an einem PointT-Gateway aus ihren Funktionslisten.
- **0.9.4** (2026-12-07) las eine iCom-Anlage vollständig über ihren
  lokalen Zugang, wenn der Cloud-Zugang ausgeschaltet ist, rechnete die
  Abtauungen aus der Energie abgeschlossener Monate heraus, ergänzte die
  Heizkurve, den Raumeinfluss und die Regelungsart eines Heizkreises als
  Einstellungen und senkte die Last des lokalen Zugangs einer K40.
- **0.9.3** (2026-11-30) brachte den lokalen Zugang für iCom-Gateways, auch
  ohne Cloud-Konto, gab Entitäten die Entitäts-IDs ihrer aktuellen Namen,
  aktivierte Bedienelemente für den Alltag standardmäßig und ergänzte weitere
  Funktionen für Raumregler, Hybridanlagen, Warmwasser und Urlaub.
- **0.9.2** (2026-11-19) brachte berechnete Werte wie die Leistungszahl, die
  eigenen Aufzeichnungen der Wärmepumpe und Bedienelemente für weitere
  Gerätefamilien, darunter Wallboxen.
- **0.9.1** (2026-11-14) behob die Cloud-Anmeldung von 0.9.0
  ([#127](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/127));
  seitdem zeigt und widerruft die Integration alte Tokens an einem lokalen
  Gateway, folgt einem Gateway an eine neue Adresse und benennt die Modelle
  der Wärmeerzeuger.
- **0.9.0** (2026-11-13) brachte den lokalen Zugang zu K40/K40RF-Gateways, den
  Betrieb ohne Cloud, die Raumregler der Plattform RRC 2.0, den Editor für
  Wochenprogramme und die Firmware-Entität.

Die Versionen davor legten die Grundlage über die Cloud: die Anmeldung mit
SingleKey ID, die dynamische Erkennung jeder Anlage, Störungen und Meldungen,
Energiezähler, Urlaub, den Bedienungsdialog und die weiteren Geräte eines
Kontos (Warmwasserbereiter, Klimageräte, Luftreiniger, Luftentfeuchter,
Wasserenthärter und Wallboxen). Seit 2026-10-20 steht die Integration im
Standardkatalog, den der Marketplace von Home Assistant ab 2026.11 und HACS
nutzen ([hacs/default#10040](https://github.com/hacs/default/pull/10040));
danke an die Maintainer von HACS für die Prüfung.

## Was als Nächstes kommt

Die nächsten Schritte ergeben sich aus den Berichten und Diagnosedaten echter
Anlagen:

- **Bestätigung an echten Anlagen:** die benannten lokalen Signale weiterer
  Heizkreise, Warmwasserkreise und Wärmepumpen, Klimageräte, die aus ihren
  Funktionslisten gelesen werden, und die Erholung des lokalen Zugangs über
  ein schwaches WLAN.
- **Mehr Werte von K30/K40-Anlagen:** Namen für Werte, die noch unbenannt
  oder deaktiviert erscheinen.
- **iCom-Gateways:** eine Diagnose, die zeigt, warum ein Wert leer bleibt,
  wenn die Anlage nur über den lokalen Zugang gelesen wird.
- **Jeder Wert, den eine Anlage sendet:** Jeder bekommt eine Entität; ist
  seine Bedeutung noch nicht sicher, startet die Entität deaktiviert.

Die Reihenfolge kann sich mit neuen Berichten ändern. Ideen und Berichte sind
in den
[Diskussionen](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions)
und [Issues](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues)
willkommen.

## Grundsätze

- Jeder Wert, den eine Anlage sendet, bekommt eine Entität; Pfade, die eine
  Anlage nicht hat, fehlen, statt Entitäten ohne Funktion zu erzeugen.
- Eine Änderung wird gegen die Grenzen geprüft, die die Anlage meldet, einmal
  gesendet und zurückgelesen; sie wird nie automatisch wiederholt.
- Die Anfragen an die Cloud bleiben in ihren Grenzen, und die Integration
  pausiert, wenn die Cloud darum bittet (siehe
  [wie oft die Integration die Cloud fragt](request-behavior.md)).

## Nicht geplant

Die Netzwerkkonfiguration eines Gateways, das Koppeln von Geräten, das
Zurücksetzen auf Werkseinstellungen, rohe EMS-Befehle, das Entfernen eines
Gateways und die Benutzerverwaltung bleiben in der App des Herstellers.

## Freigabekriterien für 1.0

- [x] Mindestens drei verschiedene Installationsprofile
  ([bestätigte Installationen](confirmed-installations.de.md)).
- [x] Tests an echten Anlagen von Bosch und Buderus.
- [x] MX300 und mindestens ein Profil mit K30/K40/MX400.
- [ ] Ein 30-Tage-Lauf ohne Kaskaden von Anfragegrenzen.
- [x] Gemessene Anfragelast an die Cloud dokumentiert
  ([Lastmessung](release.md#load-measurement-for-090-alpha2)).
- [ ] Echte Tests der erneuten Anmeldung und des Rückfalls von Sammel- auf
  Einzelabfragen.
- [ ] Nachweise für Schreiben und Rücklesen an echten Geräten für jedes
  freigegebene Bedienelement.
- [ ] Keine bekannten stillen Schreibfehler oder unbehandelten Werte von
  Aufzählungen.
- [x] Datenschutzgerecht geschwärzte Diagnosedaten von Home Assistant.
- [x] Mindestens 95 Prozent automatisierte Testabdeckung.
- [x] Prüfungen von HACS und hassfest bestanden.
- [x] Prüfung für den Standardkatalog am 2026-10-20 abgeschlossen.
- [ ] Vollständige Dokumentation zu Installation, Entfernen, Datenschutz,
  Fehlersuche und Migration.
- [x] Migrationstests für Konfigurationseinträge und eindeutige IDs.
