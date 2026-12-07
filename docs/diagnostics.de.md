# Diagnosedaten

## Diagnosedaten herunterladen

1. Öffne **Einstellungen → Geräte & Dienste**.
2. Öffne **Bosch/Buderus Home Comfort**.
3. Öffne das Drei-Punkte-Menü **⋮** neben dem Eintrag (unter „Hubs“).
4. Wähle **Diagnosedaten herunterladen** (englisch: „Download diagnostics“).

Der Dateiname beginnt mit `config_entry-`. Nur diese Datei enthält die Pfade,
die Antworten des Gateways (etwa 403 oder 404) und den lokalen Zugang; die
Diagnosedaten eines einzelnen Geräts (unten) enthalten sie nicht.

Prüfe die Datei immer, bevor du sie veröffentlichst. Die automatische
Schwärzung ist ein zusätzlicher Schutz, kein Ersatz dafür, eine Datei vor dem
Anhängen an ein öffentliches Issue durchzusehen.

Trifft ein Teil des Berichts eines Gateways auf eine Antwort unerwarteter
Form, erscheint dieses Gateway nur als
`{"label": "gateway_<n>", "error": "unavailable"}` (mit einer Debug-Meldung
im Log); die anderen Gateways und der Rest des Downloads bleiben vollständig
(0.9.3-beta.8).

### Diagnosedaten eines Geräts

Jede Geräteseite bietet ebenfalls **Diagnosedaten herunterladen** an (0.9.3).
Der Bericht eines Geräts enthält denselben Block `diagnostics_schema` und
`privacy` wie der Bericht der Integration, seit Schema 53 einen Hinweis
`note` (auf Englisch), dass die Einzelheiten nur in den Diagnosedaten des
Eintrags stehen und wie man sie herunterlädt, und, nur für dieses eine Gerät:
ob es ein übergeordnetes Gerät hat und deaktiviert ist, die Zahl seiner
Entitäten und der deaktivierten darunter, die Zahl der Entitäten nach Domäne
und nach Zustand (`value`, `unknown`, `unavailable`, `disabled`,
`not_loaded`) und eine Zeile je Entität (höchstens 500; dann ist
`entities_truncated` true) mit ihrer Domäne, ihrem Übersetzungsschlüssel,
ihrer Entitätskategorie, dem Grund, warum sie deaktiviert ist, und der Art
ihres Zustands. Er enthält keinen Messwert, keinen Namen, keine Entitäts-ID,
keine eindeutige ID und keine Seriennummer und keinen Firmware-Text außer der
Softwareversion eines Komponenten-Geräts (unten). Seine Schemanummer ist die
des Berichts der Integration (52 seit 0.9.3).

Der Bericht eines optionalen Komponenten-Geräts (0.9.3-beta.6, siehe
[Anlagenkomponenten](system-components.md#komponenten-geräte-optional))
ergänzt den Block `component`: `place` (Schlüssel des Platzes),
`place_number`, `type_number`, `type_name` (aus der Komponententabelle),
`role`, `basis` (des Typs), `role_basis` (der Rolle, zum Beispiel
`expected` für eine Rolle, die noch kein Messwert bestätigt hat), `version`
(die am Gerät gezeigte Softwareversion: der ganze Text, den die Komponente in
der gezeigten Liste meldet; keine, wenn zwei Komponenten desselben Typs am
selben Platz verschiedene melden), `reported` (jetzt aufgeführt) und
`count` (Zeilen dieses Typs an diesem Platz). Mit einer Version setzt der
Datenschutz-Block `contains_raw_resource_values: true` mit
`raw_resource_values_scope: allowlisted_technical_metadata`.

### Systemzustand

Der Systemzustand von Home Assistant (System Health, unter Einstellungen →
System → Reparaturen → ⋮ → Systeminformationen) zeigt für diese Integration
drei Zeilen, entnommen aus dem, was die Verbindungen schon wissen, und ohne
Anfrage: `cloud_accesses` und `local_accesses` zählen die Zugänge nach
Zustand (zum Beispiel `connected: 1` oder `paused: 1`), und
`last_successful_update` ist die Zeit des letzten erfolgreichen Lesens über
irgendeinen Zugang oder `none yet`. Sie nennt keine Kennung und keine
Adresse.

## Enthaltene Angaben

- gewählte Marke und Zahl der eingerichteten Gateways;
- anonymisierte Geräteklasse wie `k40`, `k40rf`, `mx300` oder `mx400`;
- konkrete kanonische logische Pfade wie
  `/heatingCircuits/hc2/operationMode`, während Gerätekennungen und nicht
  erkannte dynamische IDs geschwärzt bleiben;
- Ressourcentyp, Einheit, Abfragegruppe, Reifegrad, Standardaktivierung und
  Schreibbarkeit;
- Anzahl der erlaubten Optionen, Verweise und strukturierten Unterwerte;
- Eignung als skalares Bedienelement und ein genauer Ablehnungsgrund, bekannte
  angebotene Optionen einer Aufzählung und Zahlengrenzen freigegebener
  Bedienelemente;
- Verfügbarkeit, Aktualität, Fehlerkategorie und Zahl der Fehler in Folge;
- Pausenzustand der Abfrage je Ressource und verbleibende Pausenzeit in
  Sekunden;
- ob eine unterstützte skalare Ressource gerade keinen Wert liefert;
- begrenzte Zahl nicht angekündigter Werte einer Aufzählung, die nach dem
  Anlegen der Entität beobachtet wurden;
- Zahl der aktiven Pausen nach Ablehnungen, Wartezeit nach Anfragegrenzen und
  Zustand des Schutzschalters;
- zusammengefasste Kennzahlen zu Anfragen und Abfragen;
- ein begrenztes, bereinigtes Protokoll der letzten HTTP-Versuche bei PointT;
- unterstützte Vorlagen der Störungsressourcen, Zahl der aktiven Störungen und
  Meldungen, Zahl nach Schweregrad, bekannte aktive Codes, letztes
  erfolgreiches Lesen der Störungen und Zustand der Auswertung.

Der Bericht schließt aktuelle Messwerte, Einstellungen und Energiewerte
ausdrücklich aus. Ebenso fehlen rohe Inhalte von Meldungen und
installationsspezifische Komponenten-IDs. Fehlercodes bleiben sichtbar, weil
sie nötig sind, um einen Diagnosebericht mit der Anzeige des Geräts
abzugleichen.

## Ausgeschlossene Angaben

- Zugriffs- oder Refresh-Tokens, OAuth-Codes und Weiterleitungsadressen;
- Fingerabdrücke von Tokens, ihr Schlüssel, Kontonamen und E-Mail-Adressen;
- Gateway-IDs, IDs von Konfigurationseinträgen, Seriennummern und UUIDs;
- IP-Adressen, MAC-Adressen, SSIDs und Standortdaten;
- Firmware-Kennungen und vollständige Modellnamen, außer den Produktnamen der
  Wärmeerzeuger-Module (siehe
  [Wärmeerzeuger-Module](diagnostics.md#heat-generator-modules)) und den
  Softwareversionen, Softwarekennungen und Artikelnummern der
  Anlagenkomponenten im Block `plant` (siehe
  [Anlagenmodell](diagnostics.md#plant-model));
- vom Nutzer vergebene Namen von Heizkreisen, Warmwasserkreisen und
  Zeitprogrammen;
- aktuelle Temperaturen, Sollwerte, Betriebsarten und Energieverbrauch;
- vollständige Inhalte von Anfragen oder Antworten.
