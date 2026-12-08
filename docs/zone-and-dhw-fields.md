<!-- site:de -->

# Zone and hot water readings / Raumzonen- und Warmwasseranzeigen

Ich habe den vorhandenen Katalog um die ausgeschriebenen Pfadbestandteile
`heating` und `cooling` der Raumzonen und um die Anzeige des
Warmwasser-Gerätetyps ergänzt. Die bisherigen kürzeren Varianten `heat`,
`cool` und `heatCool` bleiben unterstützt und behalten ihre bestehenden
Kennungen.

| Neue Pfade | Darstellung |
|---|---|
| `/zones/{zone}/heating/manualRoomSetpoint` | Manueller Heizsollwert |
| `/zones/{zone}/heating/temporaryRoomSetpoint` | Vorübergehender Heizsollwert |
| `/zones/{zone}/heating/operationMode` | Heizbetriebsart |
| `/zones/{zone}/cooling/manualRoomSetpoint` | Manueller Kühlsollwert |
| `/zones/{zone}/cooling/temporaryRoomSetpoint` | Vorübergehender Kühlsollwert |
| `/zones/{zone}/cooling/operationMode` | Kühlbetriebsart |
| `/dhwCircuits/{dhw}/dhwType` | Warmwasser-Gerätetyp, standardmäßig deaktiviert |

Die Temperaturfelder benötigen `floatValue` mit der Einheit `C`, weil die
Zonen-Bedienelemente sie in Celsius schreiben und bestätigen (eine Antwort in
Fahrenheit ist dort kein gültiger Wert). Die Betriebsarten und der Gerätetyp
benötigen `stringValue`. Jede Aktualisierung prüft die aktuelle Form und den
Wert: Fehlende Werte, Fehlermarker, ungültige Formen und nachträglich
unpassende Einheiten liefern keinen Messwert, veraltete Lesungen werden nicht
verfügbar. Heizen und Kühlen erhalten unterscheidbare deutsche und englische
Namen.

Ich behalte entdeckte dynamische Zonenpfade nach einer vorübergehend ungültigen
Antwort in ihrer regulären Abfragegruppe. Das gilt auch, wenn ergänzende
Startdaten die Abfragegruppen neu aufbauen. Sobald wieder gültige Daten
vorliegen, erholen sich dieselben Anzeigen ohne erneutes Laden der Integration.

Die zusätzlichen Suchpfade entstehen nur für bereits gemeldete Komponenten:
höchstens sechs weitere Pfade je Raumzone und einer je Warmwasserkreis.
Sie verwenden das bestehende Discovery-Budget und die gemeinsamen Abfragen.
Der Gerätetyp ist standardmäßig deaktiviert und wird nach der Erkennung nicht
regelmäßig abgefragt. Diese Anzeigen erzeugen keine zusätzlichen
Gateway-Geräte. Die [Zonenbedienung](zone-controls.md) ergänzt getrennt davon
Betriebsart und manuellen Sollwert als Bedienelemente für Heizen und Kühlen.
Vorübergehende Sollwerte bleiben Anzeigen.

Der erweiterte Ressourcenindex enthält auch die dynamischen RRC-Programm-
und Zonenpfade. Das belegt deren Pfadaufbau, noch keinen passenden Adapter
oder fertigen Parser. Verzeichnisse und administrative Funktionen werden
gesondert eingeordnet.

Die automatisierten Tests verwenden synthetische Antworten. Sie decken
Formänderungen, fehlende und ungültige Werte, die Erholung und die Trennung
der Gateways ab. Eine Bestätigung an echten Raumzonen oder
Warmwasser-Gerätetypen steht noch aus.

<!-- site:en -->

## English

I added the explicit `heating` and `cooling` zone resource variants and
the DHW device-type reading to the existing catalog. The existing shorter
variants `heat`, `cool` and `heatCool` stay supported and keep their
entity identities.

| New paths | Shown as |
|---|---|
| `/zones/{zone}/heating/manualRoomSetpoint` | Manual heating setpoint |
| `/zones/{zone}/heating/temporaryRoomSetpoint` | Temporary heating setpoint |
| `/zones/{zone}/heating/operationMode` | Heating mode |
| `/zones/{zone}/cooling/manualRoomSetpoint` | Manual cooling setpoint |
| `/zones/{zone}/cooling/temporaryRoomSetpoint` | Temporary cooling setpoint |
| `/zones/{zone}/cooling/operationMode` | Cooling mode |
| `/dhwCircuits/{dhw}/dhwType` | DHW device type, disabled by default |

Temperature readings require numeric Celsius resources (`floatValue` with
the unit `C`), as the zone controls write and confirm them in Celsius (a
Fahrenheit answer is no valid value there); modes and the device type require
scalar strings (`stringValue`). Every update validates the current schema
and value: missing values, error markers, invalid shapes and units that no
longer fit give no reading, and stale readings become unavailable. Heating
and cooling use distinct localized names.

I retain discovered dynamic zone paths in their regular polling groups after
invalid samples, including when supplementary startup reads rebuild the groups.
The same readings recover when valid data returns, without reloading the integration.

Only reported components receive optional probes: six additional paths per
zone and one per DHW circuit, within the existing shared budgets and polling.
The device type is disabled by default and does not cause regular polling.
These readings add no extra gateway devices. The [zone
controls](zone-controls.md) separately add operating-mode and
manual-temperature controls for heating and cooling.
Temporary setpoints remain readings.

The extended resource index also contains the dynamic RRC program and zone
paths. This shows how these paths are built, not yet a matching adapter or a
finished parser. Directories and administrative functions are classified
separately.

Synthetic tests cover schema changes, missing/invalid values, recovery and
gateway isolation. Physical-device verification remains outstanding.
