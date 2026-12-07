<!-- site:en -->

# Corrected labels and values

I corrected six confirmed functional errors before the release of
v0.8.2-beta.6. I also updated the setup wording and corrected the numeric salt
warning rule. This work adds no new device family and does not
change existing entity IDs or the selected device layout.

| Area | Result |
|---|---|
| Sensor receive format | Decode the items envelope, choose the newest timestamped item and merge non-null fields. Reject ambiguous or malformed samples. |
| Partial state reports | Merge update responses and replace full get snapshots. Desired-only acknowledgements cannot confirm writes or refresh reported fields. |
| Freshness | Track the observation time of each field. Updating one field does not keep unrelated fields fresh. Partial messages from a new connection do not reuse the old connection's fields. |
| Configuration | Reachable PointT gateways remain selectable during an optional cloud discovery outage. Existing cloud selections are preserved; they cannot be silently transferred to another account. |
| Multipart energy | Require the supported emonValue schema before exposing converted values. Missing or incompatible type metadata makes the reading unknown. |
| Cancelled RRC writes | Invalidate the affected selection or week after cancellation. A later regular read can restore the confirmed state without repeating the PUT. |
| Water-heater temperatures | Accept only tiny floating-point conversion noise around valid integer device targets. Range and step validation still apply. |
| Salt warning | Interpret valid inputs as Float, compare their integer parts and use 20% only when the threshold resource is absent. Known failed, stale or malformed sources remain unknown. |
| Setup text | German and English now explain that controls depend on the model and reported capabilities. |

The eight BACON fixture files now contain the actual sensor envelope. Their
values remain synthetic. The tests exercise this format through normal ingest
and the existing local MQTT/WebSocket transport harness. Additional regressions
cover out-of-order samples, partial reports, missing fields, field aging,
connection changes, configuration outages, cancellation and Fahrenheit service
calls.

The original P16 test figures remain a historical result.
Final local validation: 3,036 automated cases passed, including separately
counted parameter variants, with 96.83% combined statement and branch coverage.
Ruff, format validation, strict Mypy (80 files), reproducible packaging and
import from an isolated ZIP installation passed. The separate rule check
passed all 707 filter cases and all 13 selected salt cases. German and English
have the same 585 translation keys and matching placeholders. No physical
device test was performed for these corrections.

<!-- site:de -->

## Deutsche Einordnung

Ich habe vor der Veröffentlichung von v0.8.2-beta.6 sechs bestätigte
Funktionsfehler korrigiert und die zugehörigen Gegenbeispiele in die regulären
Tests übernommen. Außerdem habe ich die Texte der Einrichtung überarbeitet und
die zahlenbasierte Regel der Salzwarnung korrigiert. Diese Arbeit fügt keine
neue Gerätefamilie hinzu und ändert weder bestehende Entity-IDs noch die
gewählte Geräteaufteilung.

| Bereich | Ergebnis |
|---|---|
| Empfangsformat der Messwerte | Die items-Hülle wird entpackt, der neueste Eintrag mit Zeitstempel gewählt und seine Felder ohne Nullwerte zusammengeführt. Mehrdeutige oder fehlerhafte Messwerte werden verworfen. |
| Teilmeldungen des Zustands | Update-Antworten werden zusammengeführt, vollständige get-Abbilder ersetzen den Zustand. Eine reine Annahme des gewünschten Zustands bestätigt keinen Schreibzugriff und frischt keine gemeldeten Felder auf. |
| Aktualität | Die Beobachtungszeit wird je Feld geführt. Die Aktualisierung eines Feldes hält andere Felder nicht frisch. Teilmeldungen einer neuen Verbindung übernehmen keine Felder der alten Verbindung. |
| Konfiguration | Erreichbare PointT-Gateways bleiben auswählbar, während die optionale Cloud-Suche ausgefallen ist. Bestehende Cloud-Auswahlen bleiben erhalten; sie können nicht stillschweigend auf ein anderes Konto übertragen werden. |
| Mehrteilige Energiewerte | Umgerechnete Werte erscheinen nur mit dem unterstützten emonValue-Schema. Fehlende oder unpassende Typangaben machen den Messwert unbekannt. |
| Abgebrochene RRC-Schreibzugriffe | Nach einem Abbruch wird die betroffene Auswahl oder Woche ungültig. Ein späteres reguläres Lesen kann den bestätigten Zustand wiederherstellen, ohne den PUT zu wiederholen. |
| Warmwassertemperaturen | Nur winziges Gleitkomma-Rauschen um gültige ganzzahlige Gerätesollwerte wird akzeptiert. Die Prüfung von Bereich und Schrittweite gilt weiterhin. |
| Salzwarnung | Gültige Eingaben werden als Gleitkommazahl gelesen, ihre Ganzzahlanteile verglichen; 20 % gelten nur, wenn die Schwellenressource fehlt. Bekannte ausgefallene, veraltete oder fehlerhafte Quellen bleiben unbekannt. |
| Einrichtungstext | Deutsch und Englisch erklären jetzt, dass die Steuerelemente vom Modell und von den gemeldeten Fähigkeiten abhängen. |

Teilmeldungen ergänzen jetzt die zuletzt bestätigten Felder. Jedes Feld behält
dabei sein eigenes Alter. Die Salzwarnung vergleicht bei gültigen Werten die
Ganzzahlanteile: 20,9 Prozent Salz bei einer Schwelle von 20 Prozent lösen
bereits eine Warnung aus. Fehlt die Schwellenressource, gelten 20 Prozent. Eine
bekannte, aber ausgefallene oder veraltete Quelle wird dadurch nicht ersetzt.
Die eigentlichen Messwerte behalten ihre Nachkommastellen.

Die acht BACON-Testdateien enthalten jetzt die tatsächliche Hülle der
Messwerte. Ihre Werte bleiben synthetisch. Die Tests prüfen dieses Format über
die normale Verarbeitung und die bestehende lokale MQTT/WebSocket-Testumgebung.
Weitere Regressionstests decken Messwerte in falscher Reihenfolge,
Teilmeldungen, fehlende Felder, das Altern von Feldern, Verbindungswechsel,
Ausfälle während der Konfiguration, Abbrüche und Dienstaufrufe in Fahrenheit
ab.

Die ursprünglichen Testzahlen von P16 bleiben ein historisches Ergebnis.
Abschließende lokale Prüfung: 3.036 automatisierte Fälle bestanden,
einschließlich separat gezählter Parametervarianten, mit 96,83 % kombinierter
Anweisungs- und Zweigabdeckung. Ruff, Formatprüfung, striktes Mypy (80
Dateien), reproduzierbare Paketerstellung und der Import aus einer isolierten
ZIP-Installation waren erfolgreich. Die separate Regelprüfung bestand alle 707
Filterfälle und alle 13 ausgewählten Salzfälle. Deutsch und Englisch haben
dieselben 585 Übersetzungsschlüssel mit übereinstimmenden Platzhaltern. Für
diese Korrekturen wurde kein Test an einem echten Gerät durchgeführt.

Diese Korrekturen ersetzen keine Geräteprüfung. Liveverhalten, Wiederverbindung
und Schreibwirkung der neuen Gerätefamilien sind weiterhin an passenden Geräten
zu bestätigen. Auch die Bedeutung der Aktivmeldung für laufende
Messwertübermittlung bleibt offen. P15 bleibt abgewählt und P14 behält ein
Anlagengerät pro PointT-Gateway. Die Korrekturen sind in v0.8.2-beta.6
enthalten. Ich habe dafür keine realen Schreibbefehle an Geräte gesendet.
