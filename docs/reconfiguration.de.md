# Neukonfiguration und erneute Erkennung der Ressourcen

Bosch/Buderus Home Comfort erkennt die Ressourcen der ausgewählten
Heizungsanlage dynamisch bei der ersten Einrichtung und bei jedem Neuladen der
Integration. Eine neue Erkennung ist sinnvoll nach einem Firmware-Update oder
nach Änderungen an Heizkreisen, Warmwasser, Wärmeerzeugern oder Gateways.

## Anlage bedienen oder Integration neu konfigurieren

**Konfigurieren > Anlage bedienen** öffnet den Dialog für die tägliche
Bedienung. Er ändert die ausgewählten Gateways nicht und startet keine neue
Erkennung. **Werte neu laden** in diesem Dialog verwendet die zuletzt
zwischengespeicherten Abfrageergebnisse; das ist weder ein Neuladen der
Integration noch eine neue Cloud-Anfrage. Siehe
[Heizungsbedienung](heating-controls.md).

Ein Eintrag im aktuellen Format (jeder neue Eintrag und jeder aus dem älteren
Format umgestellte Eintrag) verwaltet seine Gateways, Abfragen und Suchen unter
dem Zahnradsymbol (**Konfigurieren**):

- **Verbindungen →** das App-Konto **→ Geräte suchen und auswählen** wählt
  die Gateways und weiteren Cloud-Geräte aus, die über ihn genutzt werden.
  Abwählen beendet ihre Abfragen und behält ihre Entitäten.
- **Verbindungen →** der Cloud-Zugang **→ Abfragehäufigkeit** wählt das
  Abfrageprofil; ein lokaler Zugang hat **Lokale Abfragehäufigkeit und Status**
  und, bei einem K40/MX400, **Schnell lesen (10 s)**, das sich ohne Neustart des
  Zugangs ändert (siehe [lokale Abfrage](local-polling.md#fast-reads-10-s)).
- **Verbindungen →** die Open Web API hat ein eigenes Menü für ihre Gateways,
  ihren Abfragetakt und ihren Schlüssel (siehe [den
  Einstellungsdialog](dialogs.de.md#die-open-web-api-unter-verbindungen)).
- *Cloud-Zugang einer Anlage ändern* stellt eine Anlage zwischen dem
  App-Konto und der Open Web API um (siehe unten).
- **Anlage neu durchsuchen** im Hauptmenü durchsucht jede Anlage noch einmal
  nach Teilen und Werten, ohne Neuladen (siehe unten).

Bei einem solchen Eintrag sagt „Neu konfigurieren“ im Drei-Punkte-Menü nur, wo
diese Einstellungen liegen (**Konfigurieren → Verbindungen**), und ändert
nichts. Die normale Erneuerung des Tokens lädt die Integration nicht neu; die
[Verbindungswiederherstellung](connection-recovery.md#deutsch) behält den
gemeinsamen Token-Manager über Wiederholungen der Einrichtung und Neuladen
hinweg, solange die Zugangsdaten noch übereinstimmen.

## Ältere Einträge: Neu konfigurieren

Ein Eintrag, der seit einem Update von einer Version vor 0.9.0 noch nicht
eingerichtet wurde (zum Beispiel, weil er deaktiviert ist), hat noch das ältere
Format. Nur bei einem solchen Eintrag verwaltet das Menü „Neu konfigurieren“ die
Gateway-Auswahl und das Abfrageprofil und lädt seine Ressourcen neu:

1. Öffne in Home Assistant „Einstellungen → Geräte & Dienste“.
2. Suche **Bosch/Buderus Home Comfort**.
3. Öffne das Drei-Punkte-Menü auf der Karte der Integration.
4. Wähle „Neu konfigurieren“.

Home Assistant lädt zuerst die aktuelle Gateway-Liste aus der PointT-Cloud. Im
nächsten Dialog prüfst du die App-Marke, die ausgewählten Gateways und das
Abfrageprofil. Wähle **OK**, auch wenn sich keine Einstellung ändern muss:
Die Integration lädt neu und liest für jedes ausgewählte Gateway den
vollständigen Ressourcenbaum. Neu hinzugekommene unterstützte Werte werden zu
Entitäten. Registry-Einträge bewusst abgewählter Gateways werden entfernt. Ein
Wechsel zwischen Bosch und Buderus erfordert eine neue Anmeldung mit SingleKey
ID, weil die beiden Marken unterschiedliche OAuth-Konfigurationen verwenden.

Sobald der Eintrag eingerichtet ist, wird er in das aktuelle Format umgestellt,
und die oben genannten Einstellungen liegen unter
**Konfigurieren → Verbindungen**.

## Anlage neu durchsuchen

Einträge im aktuellen Format bieten in ihren Optionen
**Anlage neu durchsuchen** an. Es durchsucht die Anlage noch einmal nach Teilen
und Werten, ohne Neuladen: Jeder laufende Cloud-Zugang plant mit seiner
nächsten regulären Aktualisierung eine Erkennung, und jeder laufende lokale
Zugang durchsucht seine Ressourcen in seinen üblichen Suchfenstern erneut. Eine
iCom-Anlage, die vollständig über ihren lokalen Zugang gelesen wird (ohne
Cloud-Konto oder mit entferntem oder ausgeschaltetem Cloud-Zugang), sucht über
diesen Zugang: dieselbe Erkennung wie über die Cloud, vom Gateway gelesen. Ein
iCom-Zugang neben einer laufenden Cloud durchsucht seine Kreise erneut und
fragt die Werte, die er vorher nicht angeboten hat, sofort noch einmal ab: auch
die Werte, die nur vorübergehend fehlen, und die Werte, die er für die Cloud
liest und die er verweigert hat. Die Suche hält die üblichen Grenzen für
Anfragen ein. Sie entfernt nie eine Entität: Ein Wert, den sie nicht
wiederfindet, bleibt und wird weiter gelesen, bis seine eigene Antwort sagt,
dass es ihn nicht mehr gibt. Während Anfragen pausiert sind (zum Beispiel
nachdem die Cloud um eine Pause gebeten hat oder während das lokale Lesebudget
pausiert), während bereits eine Suche läuft oder wenn kein Zugang bereit ist,
sagt der Dialog das und startet nichts.

Ein später eingebauter Heizkreis, Warmwasserkreis oder Solarkreis wird auch
ohne diese Aktion gefunden: Die Listen dieser Kreise werden einmal pro Stunde
gelesen, und ein neuer Eintrag in einer von ihnen plant dieselbe Suche von
selbst, in denselben Grenzen. Zwischen zwei solchen Suchen liegen mindestens
sechs Stunden; ein Kreis, der aus seiner Liste verschwindet, startet nichts.

## Cloud-Zugang einer Anlage ändern

Jede Anlage nutzt höchstens einen Cloud-Zugang: das App-Konto oder, bei einem
K30/K30RF- oder K40/K40RF-Gateway, die Open Web API. Um eine Anlage auf die
andere Art umzustellen, öffne **Konfigurieren → Verbindungen →** den Zugang,
dann *Cloud-Zugang einer Anlage ändern*. Wähle die Anlage und die neue Art,
melde dich an oder gib den Schlüssel ein, und lies die Seite *Was sich
ändert*: welche Bedienelemente änderbar oder über diesen Zugang gesperrt
werden oder ihre Quelle verlieren, wie oft die Werte vorher und nachher
aktualisiert werden, welche Einstellungen Grenzen haben und welche Geräte beim
App-Konto bleiben. Bestätige
mit *Jetzt wechseln*; bedient der bisherige Zugang danach nichts mehr, kann
die Bestätigung ihn auch entfernen. Es wechselt immer eine Anlage. Entitäten,
Entitäts-IDs, Verlauf und Automationen bleiben. Zeigt der neue Zugang innerhalb
einer Stunde keine Werte, sagt ein Hinweis das. Siehe
[Zum App-Konto wechseln](open-web-api.de.md#zum-app-konto-wechseln).

## Schlüssel der Open Web API ersetzen

Nimmt das Entwicklerportal den gespeicherten Schlüssel nicht mehr an, zeigt der
Eintrag unter den Integrationen, die Aufmerksamkeit erfordern, **Open Web API:
neuer Schlüssel nötig**; gib dort einen neuen Schlüssel ein ([Schlüssel
erneuern](open-web-api.de.md#schlüssel-erneuern)). Vor dem Ablauf ersetzt du
ihn unter **Konfigurieren → Verbindungen →** die Open Web API
*→ Schlüssel*; dasselbe Formular korrigiert die angegebene Gültigkeit. Die
gewählten Anlagen, ihre Entitäten und ihr Verlauf bleiben. Widerrufe den alten
Schlüssel danach im Portal ([Schlüssel
widerrufen](open-web-api.de.md#schlüssel-widerrufen)).

## Abfrageprofile

| Profil | Betriebswerte | Bedienung und Energie | Langsame Zähler |
|---|---:|---:|---:|
| Standard | 1 Minute | 5 Minuten | 15 Minuten |
| Cloud-schonend | 2 Minuten | 10 Minuten | 30 Minuten |

Statische Informationen werden bei der Einrichtung gelesen und nicht regelmäßig
abgefragt. Geprüfte ergänzende Einzelwerte haben nach der funktionalen Erkennung
eine eigene Phase; fehlgeschlagene Lesevorgänge können sich später ohne Neuladen
erholen. „Einmal“ bedeutet ein angenommener Lesevorgang je Laden der
Integration. Ein ausdrückliches Neuladen startet eine neue Metadaten-Sitzung,
während eine automatische Wiederholung einer nicht abgeschlossenen Einrichtung
sie behält, wenn Konfiguration und Zugangsdaten unverändert sind. Eine
bestehende Pause wegen eines Ratenlimits des Kontos übersteht beides. Genaue
Pfade, Wartezeiten bei Wiederholungen und Grenzen stehen unter [Anfrageverhalten
und Wiederherstellung](request-behavior.md). Die Tabelle gehört zum App-Konto;
die Open Web API liest seltener ([Wie oft die Werte aktualisiert
werden](open-web-api.de.md#wie-oft-die-werte-aktualisiert-werden)).

Beide Profile verwenden Sammelanfragen, die Behandlung teilweise
fehlgeschlagener Anfragen, Backoff, negatives Caching und einen Circuit Breaker.
Das Cloud-schonende Profil ist für Installationen gedacht, bei denen die
PointT-Cloud wiederholt Ratenlimits meldet.

## Reparaturhinweise

Nach drei von der Cloud gemeldeten Ratenlimits innerhalb von 24 Stunden legt die
Integration einen Hinweis unter „Einstellungen → System → Reparaturen“ an. Der
angebotene Reparaturablauf stellt den betroffenen Cloud-Zugang auf die
Cloud-schonende Abfrage um; nur dieser Zugang verbindet sich neu, andere
Verbindungen bleiben aktiv (ein Eintrag im älteren Format wird neu geladen).
Anfragen, die eine
laufende Pause vor dem Senden zurückgehalten hat, zählen nicht. Ist das
Cloud-schonende Profil bereits aktiv, wird der Hinweis nicht angelegt, weil die
Reparatur nichts ändern würde; die Pausen selbst gelten weiterhin.

Ungültige Zugangsdaten werden nicht als Ratenlimit behandelt. Home Assistant
zeigt den Eintrag dann unter den Integrationen, die Aufmerksamkeit erfordern
(englisch „Attention required“), mit einer Schaltfläche, die die Anmeldung neu
startet (nicht das oben beschriebene Menü „Neu konfigurieren“). Dieselbe
Anmeldung liegt unter **Konfigurieren → Verbindungen →** App-Konto
**→ Erneut anmelden**. Bei der Open Web API zeigt der Eintrag stattdessen
**Open Web API: neuer Schlüssel nötig** (siehe oben).

Antwortet das Gateway eines lokalen Zugangs unter einer neuen Adresse (zum
Beispiel nach einem Neustart des Routers), bietet ein Hinweis
**Lokales Gateway unter neuer Adresse gefunden** an, sie zu verwenden. Das
Gateway wurde an dem bei der Einrichtung bestätigten Zertifikat erkannt, mit
einem TLS-Handshake und ohne den Token. Schalte den Schalter ein und bestätige,
um die Adresse zu speichern; das Zertifikat wird unmittelbar davor noch einmal
geprüft. Token und Zertifikat bleiben, eine neue Anmeldung ist also nicht nötig.
Der Hinweis verschwindet von selbst, wenn der Zugang sein Gateway wieder
erreicht oder Home Assistant neu startet. Details stehen unter [eine neue
Gateway-Adresse](local-setup-dialogs.md#a-new-gateway-address).
