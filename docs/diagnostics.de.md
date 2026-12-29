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
im Log); die anderen Gateways und der Rest des Downloads bleiben vollständig.

### Diagnosedaten eines Geräts

Jede Geräteseite bietet ebenfalls **Diagnosedaten herunterladen** an.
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
des Berichts der Integration.

Der Bericht eines optionalen Komponenten-Geräts (siehe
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

### Was Schema 57 ergänzt

Schema 57 ergänzt jeden lokalen Zugang unter `connections[].local[]`
(K40/MX400) um `recovery`, den Anlauf nach einer Pause (#186): `stage` (`probe`, solange
der einzelne Prüf-Lesevorgang nach einer Pause fällig ist oder läuft,
`ramp_up`, solange die nächsten Lesevorgänge noch einzeln nacheinander
laufen, sonst `normal`), `ramp_up_reads_left`, `successes_in_row`,
`pause_step` (die Fehlschläge in Folge, nach denen sich die nächste Pause
richtet; er geht erst nach zehn gelungenen Lesevorgängen in Folge, frühestens
eine Minute nach dem Prüf-Lesevorgang, auf 0 zurück), `ramp_ups` und
`ramp_ups_interrupted` (Anläufe, die eine neue Pause abbrach). Nur feste
Codes und Zahlen; `null`, solange der Zugang nicht läuft. Die
Verbindungswiederverwendung eines solchen Zugangs ergänzt
`fallbacks_ended_by_link_failure` und `reuse_failures_with_link_failures`:
Fehlschläge auf gehaltenen Verbindungen innerhalb von 15 Minuten nach einer
gescheiterten neuen Verbindung gehören zu einer schwachen Funkstrecke und
starten keinen Ausweichmodus; ein solcher Fehlschlag beendet auch einen
laufenden Ausweichmodus sofort. Schema 57 ergänzt außerdem
`gateways[].cooling_gateway_update` und im Anmeldeprotokoll
`access_token_expiry_source` (beschrieben in der englischen Fassung).

### Was Schema 56 ergänzt

Schema 56 ergänzt die Lesestatistik jedes lokalen Zugangs unter
`connections[].local[]` (K40/MX400) um die Stelle, an der eine Verbindung zum
Gateway scheiterte (#186): `failure_stages` zählt die fehlgeschlagenen
Lesevorgänge je Stufe seit dem Start des Zugangs, `recent_failures` behält die
letzten 10 davon. Die Stufen sind `tcp_connect` (keine TCP-Verbindung: keine
Antwort in der Zeit, abgelehnt oder nicht erreichbar), `tls_handshake` (TCP
verbunden, der TLS-Handshake scheiterte oder bekam keine Antwort in der Zeit),
`certificate` (der Handshake gelang mit einem anderen als dem bestätigten
Zertifikat), `request_timeout` (die Anfrage war gesendet oder die Verbindung
dafür bereit, und keine Antwort kam in der Zeit) und `response` (die Antwort
begann, brach aber ab). Jeder Fall enthält `at` (UTC), `stage`, `failure`
(den festen Fehlercode, zum Beispiel `request_timeout` oder
`connection_failed`), `connection` (`new`, `reused` oder `null` vor einer
Verbindung), `inspection` (ob es während der eigenen Zertifikatsprüfung
geschah) und `after_ms` (die Zeit seit Beginn des Lesevorgangs). Die Stufe
ergibt sich aus dem, was der Lesevorgang selbst erreicht hatte; dafür wird keine
weitere Anfrage, Verbindung oder kein weiteres Paket gesendet. Nur Codes und
Zeiten, keine Adresse, kein Pfad und kein Wert. Ab diesem Schema zählt
`pauses_total` eine Pause des Zugangs einmal, bis das Gateway wieder auf
einen Lesevorgang antwortet, nicht einmal je Pausenstufe; eine Stufe nach einem
fehlgeschlagenen Prüf-Lesevorgang zeigen `recent_failures` und das
Debug-Protokoll (siehe
[Der lokale Zugang pausiert immer wieder](setup.de.md#the-local-access-pauses-again-and-again)).
Solange der einzelne Lesevorgang nach einer Pause fällig ist oder läuft,
meldet der Zugang weiter `paused`, obwohl die Pause selbst vorbei ist: Ihr
Rest `gateway_pause_seconds` ist dann 0.

Schema 56 ergänzt außerdem `direct_probe` in `cloud_signals` (#155): Verweigert
die Cloud die Signalliste eines Gateways der K30/K40-Familie (HTTP 403, 404
oder 405), zeigt es die direkten Lesevorgänge von höchstens 8 bekannten
Signalen (Vorlauf-Sollwert, angeforderte Vorlauftemperatur, Raum-Sollwert und
Eco-Verhinderungszustand je Heizkreis): je Signal `path` und die Antwort des
Gateways, bei einer Antwort `type`, `unit` und `value`. Ein verweigertes Signal
wird erst am nächsten Tag erneut gefragt. Daraus entsteht keine Entität; die
Anfrage-Statistik zählt die Anfrage als `signals`. iCom-Gateways und Gateways,
deren lokaler Zugang die Signale selbst liest, senden keine solche Anfrage.

### Was Schema 55 ergänzt

Schema 55 ergänzt bei jedem lokalen Zugang unter `connections[].local[]`
(K40/MX400) `read_load`: `brake_active` und für jede Lesespur (`signals` für
die Signale des Reglers, `data_points` für alle anderen Werte) `percent` (die
Auslastung, derselbe Wert wie die Sensoren *Lokaler Zugang – … Auslastung*,
siehe [Lesespuren](entities.de.md#local-access-load-of-the-read-tracks)),
`needed_starts_per_minute`, `start_gap_ms`, `average_response_ms` (der
Durchschnitt der Gateway-Zeit), `average_read_ms` (der Durchschnitt der
Lesedauer von Anfang bis Ende) und `borrowable_seconds` (die Sekunden pro
Minute, die die Spur von der Signalspur leihen darf und die ihre Auslastung
mitzählt; bei der Signalspur immer 0); `null`, solange der lokale Zugang nicht läuft.
`start_spacing` zeigt Abstand und Antwortzeiten je Spur unter `tracks`
(`current_ms`, `average_response_ms`, `response_samples`, `average_read_ms`,
`read_samples`), und die Lesestatistik des lokalen Zugangs ergänzt
`gateway_wait_by_track` und `signal_list_gateway_wait` (die Gateway-Zeit der
Signalliste `/signals` allein). Nur Zahlen, kein Pfad und kein Wert.

Jeder solche lokale Zugang meldet außerdem `fast_reads` (siehe
[Schnell lesen](local-polling.md#fast-reads-10-s)): `enabled`, die gewählten
`paths` (leer, solange Schnell lesen aus ist), die jetzt alle 10 Sekunden gelesenen Pfade (`active`), gewählte Pfade,
die es nicht werden (`ignored`, mit festem Grund: `not_eligible`, `no_entity`,
`disabled`, `not_shown` oder `unconfirmed`), `suspended`, `suspend_reason`
(`brake`, `pause`, `hold` oder `load`), `extra_reads_per_minute` und
`stored_ignored` (was diese Version von einer gespeicherten Auswahl nicht
nutzen konnte: `not_an_object`, `unknown_keys`, `invalid_enabled`,
`invalid_paths`, `invalid_path`, `duplicate_paths` oder `too_many_paths`; normalerweise leer);
`null`, solange der lokale Zugang nicht läuft. Jeder Eintrag unter `resources` ergänzt
`fast` und `read_interval_seconds` (wie oft der Pfad jetzt gelesen wird; seine
Aktualität richtet sich weiter nach `target_interval_seconds`). Das sind
Ressourcenpfade, nie Werte.
Jeder solche lokale Zugang meldet außerdem `radio_rotation` (siehe
[Funkgeräte reihum](local-polling.md#radio-devices-in-turn)): `devices` (Zahl
der Funkgeräte), `devices_per_minute` und `round_seconds` (Länge einer
Runde); nur Zahlen, `null`, solange der lokale Zugang nicht läuft. Die
`runtime` jedes Gateways meldet dasselbe für die Cloud als `radio_rotation`,
dazu `paths`, `devices_per_turn`, `turn_seconds`, `next_turn`,
`turns_taken`, `catch_up_devices` (außer der Reihe gelesene Geräte nach einem
fehlenden oder abgelaufenen Wert), `full_reads` und `server_error_pauses`;
nie eine Geräte-ID.

### Was Schema 54 ergänzt

Schema 54 zählt eine lokale Antwort, die den Marker eines fehlenden Fühlers
enthält (ein offener Eingang, `na` des Systemdrucks), als `sensor_missing` in
`cloud_reasons` (vorher `local_invalid`; siehe
[Quellenauswahl](source-selection.de.md)); das ist keine Störung und gibt keine
Warnung.

Es ergänzt `entry_structure` bei der Ressource von `/heatSources/{hs}/info` und
`/heatSources/delayTimer` und bei ihren Pfaden in `tree_inventory`: die Zahl
der Einträge, die Zahl je Art (`object`, `string`, …), die Feldnamen der
Einträge (einfache Wörter mit höchstens zwei Ziffern, höchstens 32) und wie
viele andere Feldnamen es gibt, nie einen Wert.

Und es ergänzt `entry_setups`: wie oft der Eintrag seit dem Start von Home
Assistant eingerichtet wurde, und die letzten fünf Einrichtungen, jede mit
ihrer Zeit (UTC) und einem festen Grund: `start` (die erste Einrichtung beim
Start von Home Assistant), `entity_change` (eine Entität des Eintrags wurde
aktiviert; Home Assistant lädt den Eintrag etwa 30 Sekunden später neu),
`options` (die Einstellungen des Eintrags wurden geändert), `reauth` (die
Cloud-Anmeldung wurde erneuert) oder `unknown` (jedes andere Neuladen, zum
Beispiel eines aus der Oberfläche). Ein kurzer Ausfall aller Entitäten zur
Zeit einer Einrichtung ist dieses Neuladen.

Kann der lokale Zugang eines iCom-Systems nicht für den Abgleich verwendet
werden, wenn ein Cloud-Zugang (App-Konto) zu einem lokal eingerichteten
System hinzukommt (`cloud_local_first_local_unavailable` oder
`cloud_local_first_local_busy`),
nennt `detail` den Grund als festen Code, zum Beispiel `local_access_off`,
`local_busy` oder `local_unreachable`, nie einen Wert. Die vollständige Liste
der Codes steht in der [englischen Fassung](diagnostics.md) (#179).

### Systemzustand

Der Systemzustand von Home Assistant (System Health, unter Einstellungen →
System → Reparaturen → ⋮ → Systeminformationen) zeigt für diese Integration
drei Zeilen, entnommen aus dem, was die Verbindungen schon wissen, und ohne
Anfrage: `cloud_accesses` und `local_accesses` zählen die Zugänge nach
Zustand (zum Beispiel `connected: 1` oder `paused: 1`), und
`last_successful_update` ist die Zeit des letzten erfolgreichen Lesens über
irgendeinen Zugang oder `none yet`. Sie nennt keine Kennung und keine
Adresse.

## Open Web API

Ein Eintrag mit Open-Web-API-Zugang meldet ihn unter `connections[].access`:

- die Phase des Zugangs (zum Beispiel `ready`, `unavailable` oder
  `auth_required`, wenn ein neuer Schlüssel nötig ist), ob ein Schlüssel
  vorliegt, die Rechte des Schlüssels (`permission`, zum Beispiel nur lesen
  nach einer abgelehnten Änderung) und ob der Zugang beendet ist;
- die Liste der Gateways: wie viele der Schlüssel erreicht und welcher Art;
- je Gateway seinen Zustand, seine Art (K30 oder K40), wie viele Pfade das
  Gateway nicht anbietet oder ablehnt und wann die nächste Prüfung ansteht;
- die Anfragen des Tages je Gateway: die Stufe (wie viele der Anfragen des
  Tages noch frei sind), die geschätzt freien Anfragen, den Anteil für diese
  Integration, die eigenen Anfragen der letzten 24 Stunden je Zweck (zum
  Beispiel Werte, Einstellungen, Änderungen, Aufzeichnungen) und ob eine
  Pause läuft;
- Zähler der Fehler je Kategorie, die Kategorie des letzten Fehlers und wie
  oft die Antworten keine brauchbaren `RateLimit`-Werte trugen.

Der Schlüssel steht nie in den Diagnosedaten, ebenso wenig die Anfrage-ID
(`requestId`) einer Antwort. Jedes Gateway erscheint als laufende Nummer
(`gateway`) statt mit seiner ID. Das Herunterladen sendet keine Anfrage an
die Open Web API und braucht keine der Anfragen des Tages
([Open Web API](open-web-api.de.md#anfragen-des-tages)).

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
- der Schlüssel der Open Web API und die Anfrage-IDs (`requestId`) ihrer
  Antworten;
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
