# Projektstand

Diese Seite zeigt, was umgesetzt ist, was an echten Anlagen getestet wurde und
was offen ist. Sie beschreibt vorhandenen und geprüften Code, keine Pläne; die
Pläne stehen in der [Roadmap](roadmap.de.md).

Stand von **0.9.5**, der aktuellen stabilen Version seit 2026-12-21. Was jede
Version enthält und was an echten Geräten getestet wurde, steht im
[CHANGELOG](../CHANGELOG.md); die bisher gemeldeten Installationen stehen
unter [bestätigte Installationen](confirmed-installations.de.md). Sofern das
CHANGELOG oder diese Seite nichts anderes sagen, ist eine Funktion mit
simulierten Gateways und Antworten getestet, und ein neuer Schreibweg ist
erwartet, aber an keiner echten Anlage getestet.

## Stand nach Bereichen

| Bereich | Stand | Wichtigste verbleibende Arbeit |
|---|---|---|
| Anlagen und Gateways | K30/K30RF, K40/K40RF, MX300, MX400, iCom-Gateways (KM200, KM100, KM50, IP inside, MB LAN 2) und Raumregler der Plattform RRC 2.0 (TC100.2, CT200); siehe [unterstützte Systeme](compatibility.de.md) | Ein CT200 wurde noch nicht gemeldet |
| Anmeldung | SingleKey ID mit dem Konto von MyBuderus, HomeCom Easy oder IVT Anywhere II; Erneuerung der Anmeldung und Wiederherstellung der Verbindung (siehe [Verbindungswiederherstellung](connection-recovery.md)) | Echte Tests der erneuten Anmeldung und im Dauerbetrieb |
| Lokaler Zugang | K40/K40RF (MX400) und iCom-Gateways, auch ohne Cloud-Konto; Betrieb ohne Cloud (siehe [Cloud- und lokaler Zugang](operation-without-cloud.de.md)) | Die lokalen Werte weiterer Heizkreise, Warmwasserkreise und Wärmepumpen einer K40 an einer echten Anlage |
| Erkennung | Dynamisch, ohne `hc1`, `dhw1` oder `hs1` vorauszusetzen; erneute Suche nach einem Firmware-Update oder einer Änderung der Anlage (siehe [Neukonfiguration](reconfiguration.de.md)) | Weitere Installationsprofile beobachten |
| Abfrage und Grenzen der Cloud | Gruppierte Abfragen, Pausen nach Anfragegrenzen, Teilergebnisse (siehe [Anfrageverhalten](request-behavior.md)) | Ein 30-Tage-Lauf ohne Kaskaden von Anfragegrenzen |
| Werte | Heizkreise, Warmwasser, Wärmeerzeuger, Energie, Anlagenwerte, Störungen und Meldungen (siehe [Entitäten](entities.de.md)) | Namen für Werte, die noch unbenannt oder deaktiviert erscheinen |
| Energie und berechnete Werte | Direkte Zähler, berechnete Umweltenergie, Leistungszahl und Arbeitszahlen, Abtauungen, die eigenen Aufzeichnungen der Anlage mit ihrem Import in die Statistik (siehe [berechnete Werte](calculated-values.de.md)) | Langzeitbeobachtung an weiteren Anlagen |
| Bedienelemente | Gegen die gemeldeten Grenzen geprüft, einmal gesendet und zurückgelesen; Bedienelemente für den Alltag standardmäßig aktiviert | Nachweise für Schreiben und Rücklesen an echten Geräten für jedes Bedienelement |
| Zeitprogramme und Urlaub | Editor für Wochenprogramme, Urlaubskalender, ältere Urlaubsformate von iCom und WDDW2 (siehe [Urlaubszeiträume](holiday-periods.de.md)) | Bearbeiten von Schaltpunkten an einem echten Raumregler |
| Raumregler | Alltagsfunktionen an einem TC100.2 bestätigt (siehe [Raumregler](room-controllers.md)) | Die übrigen Funktionen an echten Reglern |
| Weitere Geräte | Wallboxen, Klimageräte, Luftentfeuchter, Luftreiniger, Warmwasserbereiter und Wasserenthärter (siehe [Gerätefamilien](device-support-plan.de.md)) | Mehrere Bedienelemente sind an echten Geräten ungetestet |
| Diagnose | Automatisch geschwärzter Download je Eintrag und je Gerät, Schema 56 (siehe [Diagnose](diagnostics.de.md)) | Weitere echte Supportfälle beobachten |
| Tests und Prüfungen | Mindestens 95 Prozent Abdeckung; HACS, hassfest und CodeQL; die vollständige Testreihe unter Home Assistant 2026.5.4, 2026.9.2 und der aktuellen Version | – |

## Akzeptierte Abweichungen

- Energiedaten werden alle 5 Minuten (10 im Cloud-schonenden Profil) statt
  alle 10 Minuten gelesen.
- Statische Werte werden nur bei der Erkennung gelesen und nicht erneut nach
  24 Stunden.

Beide Abweichungen sind für dieses Projekt akzeptiert. Was in der App von
Bosch oder Buderus bleibt und wo die Integration bewusst anders arbeitet als
die App, steht unter
[Unterstützte Systeme](compatibility.de.md#in-der-app-erledigt-und-bewusste-unterschiede).
