# Resource names and languages / Ressourcennamen und Sprachen

## English

I corrected all 29 German fallback names identified in finding B03. Both
languages now share one path-specific mapping
in `resource_catalog.py`. Matching keeps the parent path and replaces only one
circuit or zone ID. Unknown paths retain their existing fallback.

I keep entity names and logical circuit/group names in the Home Assistant
system language. Home Assistant 2026.10.1 also loads native entity-name
translations in that language and stores the original name centrally.
Moving these dynamic names into translation JSON would not make them follow
each profile.

The profile language controls translated dialog headings, field labels and
known enum option labels. Generated circuit choices under “Apply for” use the
system language too. A custom HA entity name takes precedence. Names supplied
by the installation are retained except for the existing translation of
recognized vendor defaults.

After changing the system language, reload the integration or restart Home
Assistant to refresh generated names. A profile-language change alone does
not rename entities. I add no registry migration: existing unique IDs,
entity IDs, user names and user-disabled entries stay in place. Statistics
continue to use the existing entity IDs. Newly created entities can naturally
receive an ID derived from the current system-language name.

The holiday form continues to show date and time beside each other, without
a seconds input, and a delete button for an existing period.

## Deutsch

Ich habe die 29 englischen Ersatznamen aus Befund B03 ergänzt. Die gemeinsame
Zuordnung berücksichtigt den vollständigen Pfad.
Dadurch wird etwa `gas` im Energiepreis-Pfad als „Gaspreis“ bezeichnet,
ohne andere Gaswerte umzubenennen.

Entitätsnamen, logische Gruppen und erzeugte Kreisauswahlen folgen der
Home-Assistant-Systemsprache. Auch die native Übersetzung von Entitätsnamen
arbeitet in HA 2026.10.1 auf dieser Grundlage. Die Profilsprache bestimmt
übersetzte Dialogüberschriften, Feldnamen und bekannte Auswahltexte.
Deshalb kann ein englischer Urlaubsdialog die deutsche Kreisauswahl
„Heizkreis 1“ enthalten.

Eigene Entitätsnamen haben Vorrang. Von der Anlage übernommene Namen bleiben
ebenfalls erhalten; bekannte allgemeine Herstellernamen werden weiterhin
wie bisher übersetzt. Nach einem Wechsel der Systemsprache aktualisiert
ein Neuladen der Integration oder ein HA-Neustart die erzeugten Namen.
Die Profilsprache allein löst keine Umbenennung aus.

Ich ändere keine Registry-Identitäten und ersetze keine selbst vergebenen
Namen. Bestehende IDs, vom Nutzer deaktivierte Entitäten und die Zuordnung
zu Statistikreihen bleiben erhalten. Bei neu angelegten Entitäten kann die
aktuelle Systemsprache wie üblich auch die erstmalige Entitäts-ID prägen.

## Reviewed names / Geprüfte Namen

Every resource path with a name of its own (the path tables of
`resource_catalog.py`), with its name in German and English; a test keeps
this table complete. `*` denotes exactly one advertised circuit, zone or
ventilation ID, `hm*` one holiday slot, whose number is N in the name.

Jeder Ressourcenpfad mit eigenem Namen (die Pfadtabellen in
`resource_catalog.py`), mit seinem deutschen und englischen Namen; ein Test
hält diese Tabelle vollständig. `*` steht für genau eine gemeldete Kreis-,
Zonen- oder Lüftungskennung, `hm*` für einen Urlaubsplatz, dessen Nummer im
Namen N ist.

| Path / Pfad | Deutsch | English |
|---|---|---|
| `/dhwCircuits/*/extraDhw/activationStatus` | Extra-Warmwasser aktiv | Extra hot water active |
| `/dhwCircuits/*/extraDhw/stopTemp` | Extra-Warmwasser Stopptemperatur | Extra hot water stop temperature |
| `/dhwCircuits/*/extraDhw/time` | Extra-Warmwasser Dauer | Extra hot water duration |
| `/dhwCircuits/*/activeDhwTimeProgram` | Aktives Zeitprogramm | Active schedule |
| `/heatingCircuits/*/switchPrograms/A` | Zeitprogramm A | Time program A |
| `/heatingCircuits/*/switchPrograms/B` | Zeitprogramm B | Time program B |
| `/dhwCircuits/*/switchPrograms/A` | Zeitprogramm A | Time program A |
| `/dhwCircuits/*/switchPrograms/B` | Zeitprogramm B | Time program B |
| `/heatSources/hybrid/controlStrategy` | Hybrid-Regelungsstrategie | Hybrid control strategy |
| `/heatSources/hybrid/outdoorStatus` | Verbindungsstatus der Außeneinheit | Outdoor unit connection status |
| `/heatSources/hybrid/outdoorVariant` | Variante der Außeneinheit | Outdoor unit variant |
| `/heatSources/hybrid/reminderDate` | Energiepreis-Erinnerung: Datum | Energy price reminder date |
| `/heatSources/hybrid/reminderEnable` | Energiepreis-Erinnerung aktiviert | Energy price reminder enabled |
| `/heatSources/hybrid/reminderLapsed` | Energiepreis-Erinnerung fällig | Energy price reminder due |
| `/heatSources/additionalHeater/powerElecActualModulation` | Modulation Zuheizer | Auxiliary heater modulation |
| `/heatSources/fallbackOperation/status` | Ersatzbetrieb | Fallback operation |
| `/heatSources/hybrid/controlType` | Hybrid-Regelungsart | Hybrid control type |
| `/heatSources/hybrid/llhTemperature` | Temperatur hydraulische Weiche | Low loss header temperature |
| `/heatSources/hybrid/oduSystemPressure` | Systemdruck Außeneinheit | Outdoor unit system pressure |
| `/heatingCircuits/*/targetSupplyTemp` | Vorlauf-Solltemperatur | Target supply temperature |
| `/heatingCircuits/*/heatingFlowSetpoint` | Vorlauf-Sollwert Heizen | Heating supply setpoint |
| `/heatSources/CHpumpModulation` | Modulation Primärpumpe | Primary pump modulation |
| `/heatingCircuits/*/pumpModulation` | Pumpenmodulation | Pump modulation |
| `/heatSources/applianceSupplyTemperature` | Vorlauftemperatur Wärmeerzeuger | Heat source supply temperature |
| `/heatSources/supplyTemperatureSetpoint` | Vorlauf-Solltemperatur Wärmeerzeuger | Heat source supply setpoint |
| `/system/sensors/temperatures/switch` | Temperatur hydraulische Weiche | Low loss header temperature |
| `/heatingCircuits/*/status` | Kreisstatus | Circuit status |
| `/dhwCircuits/*/status` | Kreisstatus | Circuit status |
| `/dhwCircuits/*/workingTime` | Betriebszeit | Operating time |
| `/dhwCircuits/*/waterFlow` | Wasserdurchfluss | Water flow |
| `/heatSources/workingTime/centralHeating` | Betriebszeit Heizen | Heating operating time |
| `/heatSources/workingTime/secondBurner` | Betriebszeit Zuheizer | Auxiliary heater operating time |
| `/system/appliance/actualSupplyTemperature` | Vorlauftemperatur Gerät | Appliance supply temperature |
| `/heatSources/burnerModulationSetpoint` | Modulations-Sollwert | Modulation setpoint |
| `/heatSources/powerSetpoint` | Leistungs-Sollwert | Power setpoint |
| `/heatSources/fanSpeed_setpoint` | Lüfterdrehzahl-Sollwert | Fan speed setpoint |
| `/heatSources/nominalCHPower` | Nennleistung Heizen | Nominal heating power |
| `/heatSources/nominalDHWPower` | Nennleistung Warmwasser | Nominal hot water power |
| `/heatSources/ChimneySweeper` | Schornsteinfeger-Betrieb | Chimney sweeper mode |
| `/heatSources/hs*/actualModulation` | Modulation | Modulation |
| `/heatSources/hs*/flameStatus` | Wärmeerzeuger aktiv | Heat source active |
| `/heatingCircuits/*/fastHeatupFactor` | Schnellaufheizung | Fast heat-up factor |
| `/heatingCircuits/*/temperatureRoomSetpoint` | Raum-Solltemperatur | Room setpoint temperature |
| `/system/minOutdoorTemp` | Minimale Außentemperatur | Minimum outdoor temperature |
| `/system/systemType` | Anlagenart | System variant |
| `/heatSources/energyMonitoring/consumption` | Verbrauch Energie-Monitoring | Energy monitoring consumption |
| `/heatingCircuits/*/supplyTemperatureSetpoint` | Vorlauf-Solltemperatur | Supply temperature setpoint |
| `/heatSources/actualPower` | Aktuelle Leistung Wärmeerzeuger | Heat source current power |
| `/heatSources/actualCHPower` | Aktuelle Leistung Heizen | Current heating power |
| `/heatSources/actualDHWPower` | Aktuelle Leistung Warmwasser | Current hot water power |
| `/heatSources/chimneyTemperature` | Abgastemperatur Wärmeerzeuger | Heat source flue gas temperature |
| `/system/sensors/temperatures/hotWater_t2` | Warmwassertemperatur 2 | Hot water temperature 2 |
| `/heatSources/burnerPowerSetpoint` | Brennerleistung Sollwert | Burner power setpoint |
| `/heatSources/gasAirPressure` | Gas-Luft-Druck | Gas air pressure |
| `/heatSources/energyMonitoring/tankLevel` | Energie-Monitoring Tankstand | Energy monitoring tank level |
| `/heatSources/energyMonitoring/minTankLevel` | Energie-Monitoring minimaler Tankstand | Energy monitoring minimum tank level |
| `/heatSources/energyMonitoring/maxTankLevel` | Energie-Monitoring maximaler Tankstand | Energy monitoring maximum tank level |
| `/heatSources/energyMonitoring/correctionFactor` | Energie-Monitoring Korrekturfaktor | Energy monitoring correction factor |
| `/heatSources/energyMonitoring/startDateTime` | Energie-Monitoring Startzeit | Energy monitoring start time |
| `/gateway/instAccess` | Fachmannzugang | Installer access |
| `/gateway/instWriteAccess` | Fachmann-Schreibzugriff | Installer write access |
| `/gateway/logging/userAcceptance` | Protokollierung freigegeben | Logging accepted |
| `/system/sensors/temperatures/chimney` | Abgastemperatur (Systemfühler) | Flue gas temperature (system sensor) |
| `/system/sensors/temperatures/return` | Rücklauftemperatur (Systemfühler) | Return temperature (system sensor) |
| `/system/sensors/temperatures/supply_t1` | Vorlauftemperatur T1 | Supply temperature T1 |
| `/system/sensors/temperatures/supply_t1_setpoint` | Vorlauf-Sollwert T1 | Supply setpoint T1 |
| `/heatingCircuits/*/heatCurveMin` | Heizkurve Fußpunkt | Heating curve base point |
| `/heatingCircuits/*/heatCurveMax` | Heizkurve Endpunkt | Heating curve end point |
| `/heatingCircuits/*/roomInfluence` | Raumeinfluss | Room influence |
| `/heatingCircuits/*/awayTemperature` | Abwesenheitstemperatur | Away temperature |
| `/heatingCircuits/*/temperatureLevels/awayTemperature` | Abwesenheitstemperatur | Away temperature |
| `/heatingCircuits/*/cooling/outdoorThreshold` | Kühlen: Außentemperaturgrenze | Cooling: outdoor temperature limit |
| `/heatingCircuits/*/cooling/roomTempSetpoint` | Kühlen: Raum-Solltemperatur | Cooling: room setpoint |
| `/heatingCircuits/*/cooling/temperatureLevels/on` | Kühlen: Temperaturstufe | Cooling: target temperature level |
| `/heatingCircuits/*/cooling/operationMode` | Kühlen: Betriebsart | Cooling: operation mode |
| `/heatingCircuits/*/cooling/controlType` | Kühlen: Regelungsart | Cooling: control type |
| `/heatingCircuits/*/cooling/manualRoomSetpoint` | Kühlen: Manueller Sollwert | Cooling: manual setpoint |
| `/heatingCircuits/*/cooling/temporaryRoomSetpoint` | Kühlen: Vorübergehender Raum-Sollwert | Cooling: temporary room setpoint |
| `/heatingCircuits/*/openWindowDetection/enabled` | Fenster-offen-Erkennung | Open window detection |
| `/heatingCircuits/*/suWiCoolingThreshold` | Kühlbeginn Außentemperatur | Cooling start outdoor temperature |
| `/heatingCircuits/*/suWiSwitchMode` | Sommer-/Winterumschaltung | Summer/winter switching |
| `/heatingCircuits/*/suWiThreshold` | Heizgrenze Außentemperatur | Heating limit outdoor temperature |
| `/heatingCircuits/*/temporaryRoomSetpoint` | Vorübergehender Raum-Sollwert | Temporary room setpoint |
| `/pool/setpointTemp` | Pool-Solltemperatur | Pool target temperature |
| `/solarCircuits/*/pumpModulation` | Modulation der Solarpumpe | Solar pump modulation |
| `/system/energyTariff/electricity` | Strompreis | Electricity price |
| `/system/energyTariff/gas` | Gaspreis | Gas price |
| `/system/energyTariff/oil` | Ölpreis | Oil price |
| `/system/energyTariff/pv` | Einspeisevergütung | Feed-in tariff |
| `/system/lowNoise/mode` | Leiser Betrieb: Betriebsart | Low-noise operation mode |
| `/system/lowNoise/duration` | Leiser Betrieb: Dauer | Low-noise operation: duration |
| `/system/silentMode/powerReduction` | Flüstermodus: Leistungsreduzierung | Silent mode: power reduction |
| `/system/silentMode/startTime` | Flüstermodus: Startzeit | Silent mode: start time |
| `/system/silentMode/stopTime` | Flüstermodus: Endzeit | Silent mode: stop time |
| `/gateway/update/enabled` | Automatische Updates | Automatic updates |
| `/gateway/update/lastCheck` | Letzte Update-Prüfung | Last update check |
| `/gateway/update/lastUpdate` | Letztes Update | Last update |
| `/gateway/leds/inactivityTimeout` | LED-Abschaltzeit | LED switch-off time |
| `/gateway/wifi/rssi` | WLAN-Signalstärke | Wi-Fi signal strength |
| `/gateway/wifi/ip/ipv4` | WLAN-IPv4-Adresse | Wi-Fi IPv4 address |
| `/gateway/wifi/ip/ipv6` | WLAN-IPv6-Adresse | Wi-Fi IPv6 address |
| `/gateway/wifi/mac` | WLAN-MAC-Adresse | Wi-Fi MAC address |
| `/gateway/tosAccepted` | Nutzungsbedingungen akzeptiert | Terms of use accepted |
| `/system/dateTime` | Systemzeit | System time |
| `/gateway/wizardStepsDone` | Abgeschlossene Einrichtungsschritte | Completed setup steps |
| `/heatSources/*/refrigerant/compressorActualSpeed` | Kompressor-Istdrehzahl | Compressor speed |
| `/heatSources/*/refrigerant/status` | Kältekreis-Status | Refrigerant circuit status |
| `/heatSources/additionalHeater/flowTemp` | Vorlauftemperatur primär (TC1) | Primary supply temperature (TC1) |
| `/dhwCircuits/*/tddayTime` | Startzeit der thermischen Desinfektion | Thermal disinfection start time |
| `/dhwCircuits/*/tdweekDay` | Tag der thermischen Desinfektion | Thermal disinfection day |
| `/ventilation/*/ventilationLevels/min` | Lüftungsstufe: Feuchteschutz (min) | Ventilation level: moisture protection (min) |
| `/ventilation/*/ventilationLevels/red` | Lüftungsstufe: Reduzierte Lüftung (red) | Ventilation level: reduced (red) |
| `/ventilation/*/ventilationLevels/nom` | Lüftungsstufe: Nennlüftung (nom) | Ventilation level: nominal (nom) |
| `/ventilation/*/ventilationLevels/max` | Lüftungsstufe: Intensivlüftung (max) | Ventilation level: intensive (max) |
| `/ventilation/*/ventilationLevels/dem` | Lüftungsstufe: Bedarfslüftung (dem) | Ventilation level: demand (dem) |
| `/ventilation/*/ventilationLevels/off` | Lüftungsstufe: Aus | Ventilation level: off |
| `/system/seasonOptimizer/coolingThreshold` | Kühlbeginn Außentemperatur | Cooling start outdoor temperature |
| `/system/seasonOptimizer/heatingThreshold` | Heizgrenze Außentemperatur | Heating limit outdoor temperature |
| `/ventilation/*/sensors/supplyTemp` | Zulufttemperatur | Supply air temperature |
| `/ventilation/*/summerBypass/enable` | Sommer-Bypass-Freigabe | Summer bypass release |
| `/ventilation/*/summerBypass/duration` | Dauer Sommer-Bypass | Summer bypass duration |
| `/ventilation/*/sensors/exhaustTemp` | Fortlufttemperatur | Exhaust air temperature |
| `/ventilation/*/sensors/extractTemp` | Ablufttemperatur | Extract air temperature |
| `/ventilation/*/sensors/outdoorTemp` | Außenlufttemperatur | Outdoor air temperature |
| `/ventilation/*/sensors/internalAirQuality` | Luftqualität innen | Indoor air quality |
| `/ventilation/*/sensors/internalHumidity` | Luftfeuchtigkeit innen | Indoor humidity |
| `/ventilation/*/demand/indoorAirQuality` | Bedarf nach Luftqualität | Air quality demand |
| `/ventilation/*/demand/relativeHumidity` | Bedarf nach Luftfeuchtigkeit | Humidity demand |
| `/system/awayMode/temperature` | Abwesenheitstemperatur | Away temperature |
| `/dhwCircuits/*/sensor/airBoxTemperature` | Lufttemperatur im Gerätegehäuse | Casing air temperature |
| `/dhwCircuits/*/sensor/exhaustFlueGasTemperature` | Abgastemperatur | Exhaust gas temperature |
| `/dhwCircuits/*/sensor/externalTankTemperature` | Externe Speichertemperatur | External tank temperature |
| `/dhwCircuits/*/sensor/heatExchangerFlueGasTemperature` | Abgastemperatur am Wärmetauscher | Heat exchanger flue gas temperature |
| `/dhwCircuits/*/sensor/heatExchangerTemperature` | Wärmetauschertemperatur | Heat exchanger temperature |
| `/dhwCircuits/*/monitorValues` | Warmwasser-Messwerte | Hot water monitoring values |
| `/dhwCircuits/*/outTemp` | Zapftemperatur | Tap water temperature |
| `/dhwCircuits/*/volumeFlow` | Zapfmenge | Tap water flow |
| `/solarCircuits/*/dhwTankTemperature` | Speichertemperatur Solar | Solar tank temperature |
| `/gateway/wifi/versionFirmware` | WLAN-Firmwareversion | Wi-Fi firmware version |
| `/gateway/wifi/versionFirmwareBuild` | WLAN-Firmware-Build | Wi-Fi firmware build |
| `/gateway/hmip/versionOS` | HmIP-Betriebssystemversion | HmIP OS version |
| `/gateway/hmip/versionApplication` | HmIP-Anwendungsversion | HmIP application version |
| `/gateway/dataProcessing/status` | Datenverarbeitungsstatus | Data processing status |
| `/gateway/dataProcessing/progress` | Fortschritt Datenverarbeitung | Data processing progress |
| `/gateway/internetTimeStatus` | Status Internetzeit | Internet time status |
| `/heatSources/actualSupplyTemperature` | Vorlauftemperatur Anlage; mit Wärmepumpe: Vorlauftemperatur Anlage (T0) | System supply temperature; with a heat pump: System supply temperature (T0) |
| `/heatSources/returnTemperature` | Rücklauf zum Wärmeerzeuger | Return to the heat source |
| `/heatSources/Source/eHeater/status` | Status elektrischer Zuheizer | Auxiliary heater status |
| `/heatSources/additionalHeater/operationMode` | Betriebsart des Zuheizers | Auxiliary heater operation mode |
| `/heatSources/additionalHeater/primary/status` | Status des primären Zuheizers | Primary auxiliary heater status |
| `/heatSources/additionalHeater/primary/type` | Typ des primären Zuheizers | Primary auxiliary heater type |
| `/heatSources/compressor/status` | Status Kompressor | Compressor status |
| `/heatSources/compressor/powerElecActual` | Elektrische Leistung Kompressor | Compressor electric power |
| `/heatSources/eHeater/powerElecActual` | Leistung Zuheizer | Auxiliary heater power |
| `/system/update/status` (since 0.9.3-beta.8, name of the entity translation) | Softwareupdate | Software update |
| `/system/update/report` (since 0.9.3-beta.8, name of the entity translation) | Softwareupdate-Bericht | Software update report |
| `/system/powerConstraints/…` (since 0.9.3-beta.8, from the cloud) | the names of the same local readings, for example EVU-Sperre, Leistungsbegrenzung: Kältekreis | the names of the same local readings, for example Utility power block, Power limitation: refrigerant circuit |
| `/heatSources/currentEmergencyMode` | Notbetrieb | Emergency mode |
| `/heatSources/passiveCooling/inflowTemp` | Eintrittstemperatur passive Kühlung | Passive cooling inlet temperature |
| `/heatSources/pvContactState` | PV-Kontaktstatus | PV contact status |
| `/heatSources/smartFunction/active` | Smart Function aktiv | Smart Function active |
| `/heatSources/smartFunction/enabled` | Smart Function aktiviert | Smart Function enabled |
| `/heatSources/standbyMode` | Standby-Betrieb | Standby mode |
| `/system/awayMode/enabled` | Abwesenheitsmodus | Away mode |
| `/system/appliance/enabled` | Anlage aktiviert | System enabled |
| `/system/appliance/maintenanceRequest` | Wartungsanforderung | Maintenance request |
| `/system/appliance/firstMaintenanceRequest` | Erste Wartungsanforderung | First maintenance request |
| `/system/appliance/lockingError` | Verriegelnde Störung | Locking fault |
| `/system/powerGuard/active` | Power Guard aktiv | Power Guard active |
| `/system/powerLimitation/active` | Leistungsbegrenzung aktiv | Power limitation active |
| `/system/silentMode/enabled` | Flüstermodus aktiviert | Silent mode enabled |
| `/pv/enable` | Photovoltaik aktiviert | Photovoltaics enabled |
| `/pv/surplusAvailable` | PV-Überschuss verfügbar | PV surplus available |
| `/holidayMode/activeModes` | Aktive Urlaubsmodi | Active holiday modes |
| `/holidayMode/configuration` | Urlaubskonfiguration | Holiday configuration |
| `/holidayMode/list` | Urlaubszeiten | Holiday periods |
| `/system/holidayMode` | Urlaubsmodus | Holiday mode |
| `/system/globalSeasonOptimizer/currentMode` | Aktueller Heiz-/Kühlstatus | Current heating/cooling status |
| `/system/seasonOptimizer/mode` | Saisonumschaltung | Season switching |
| `/system/iSRC/supportStatus` | iSRC-Unterstützung | iSRC support |
| `/system/iSRC/installationStatus` | iSRC-Installationsstatus | iSRC installation status |
| `/system/variableTariff/supportStatus` | Variabler Tarif – Unterstützung | Variable tariff – support |
| `/system/variableTariff/ch/optimization` | Tarifoptimierung Heizen | Tariff optimization heating |
| `/system/variableTariff/dhw/optimization` | Tarifoptimierung Warmwasser | Tariff optimization hot water |
| `/system/variableTariff/ch/status` | Tarifstatus Heizen | Tariff status heating |
| `/system/variableTariff/dhw/status` | Tarifstatus Warmwasser | Tariff status hot water |
| `/system/sensors/outdoorTemperatures/t1` | Außentemperatur | Outdoor temperature |
| `/systemStates/compressor` | Status Kompressor | Compressor status |
| `/heatingCircuits/*/cooling/switchPrograms/A` | Zeitprogramm Kühlung | Cooling time program |
| `/zones/*/switchPrograms/heating` | Zeitprogramm Heizen | Heating time program |
| `/zones/*/switchPrograms/cooling` | Zeitprogramm Kühlen | Cooling time program |
| `/ventilation/*/switchPrograms/cp` | Zeitprogramm Lüftung | Ventilation time program |
| `/dhwCircuits/*/switchPrograms/program1` | Zeitprogramm Warmwasser | Hot water time program |
| `/system/holidayModes/hm*/delete` | Urlaubszeit N – Löschen | Holiday N – Delete |
| `/system/holidayModes/hm*/hcMode` | Urlaubszeit N – Heizung | Holiday N – Heating |
| `/system/holidayModes/hm*/dhwMode` | Urlaubszeit N – Warmwasser | Holiday N – Hot water |
| `/system/holidayModes/hm*/fixTemperature` | Urlaubszeit N – Konstante Temperatur | Holiday N – Constant temperature |


## One name per device / Ein Name je Gerät

No two active entities of one device have the same name, in any of the 19
languages: a test sets up every test plant as a new installation in each
language and compares the names Home Assistant shows. The only exception
is a plant whose heating circuits have the same name, set on the
controller; the entities of a circuit are named after it. Since
0.9.3-beta.7 the cooling threshold of a circuit's cooling settings
(`cooling/outdoorThreshold`) is named like the other cooling settings,
*Cooling: outdoor temperature limit*, apart from the cooling threshold next
to the heating limit (`suWiCoolingThreshold`, *Cooling start outdoor
temperature*); before, both had the same name. Since 0.9.3-beta.8 their
entity IDs follow these names.

Keine zwei aktiven Entitäten eines Geräts haben denselben Namen, in keiner
der 19 Sprachen: Ein Test richtet jede Testanlage in jeder Sprache neu ein
und vergleicht die Namen, die Home Assistant anzeigt. Die einzige Ausnahme
ist eine Anlage, deren Heizkreise am Regler denselben Namen haben; die
Entitäten eines Kreises heißen nach ihm. Seit 0.9.3-beta.7 heißt die
Kühlschwelle der Kühleinstellungen eines Kreises (`cooling/outdoorThreshold`)
wie die anderen Kühleinstellungen, *Kühlen: Außentemperaturgrenze*, und
unterscheidet sich so von der Kühlschwelle neben der Heizgrenze
(`suWiCoolingThreshold`, *Kühlbeginn Außentemperatur*); vorher hatten beide
denselben Namen. Ihre Entitäts-IDs bleiben.

## Entity IDs of renamed readings / Entitäts-IDs umbenannter Werte

Up to 0.9.3-beta.6 some readings had the name of another reading on the same
device, so Home Assistant gave them that entity ID with its number (`_2`,
`_3` …). Since 0.9.3-beta.7 they have names of their own: the readings of
the holiday slots of the older format (`hmN`, named with the slot number
`N`), the hot water readings of the variable tariff, the hot water setpoint
of a room controller (before named like the measured hot water temperature)
and, in Spanish, French, Italian and Portuguese, the active heat source of a
hybrid system (before named like "Heat source active"). A new installation
gives them the entity IDs of these names. At the first start after the
update I change an entity ID that Home Assistant made from the old name once
to the new one, before the entities are added and only when it is free (see
[older holiday formats](legacy-holidays.md) for the exact rule). For the
other readings only the slot readings also move without a number; the
others move only from a numbered entity ID.

I also corrected three translations that gave two different readings one
name: in French and Swedish the exhaust air temperature (French
"Température de l'air rejeté", Swedish "Avluftstemperatur"; the extract air
keeps "air extrait" and "Frånluft"), and in French and Italian the low-noise
operation, which had the name of the silent mode. A new installation gives
these readings and controls entity IDs of their own. An existing
installation keeps their entity IDs: the free entity ID would be the one the
other reading had, and an automation would then silently act on another
value.

Bis 0.9.3-beta.6 hatten manche Werte den Namen eines anderen Werts am selben
Gerät, daher hat Home Assistant ihnen dessen Entitäts-ID mit seiner Nummer
(`_2`, `_3` …) gegeben. Seit 0.9.3-beta.7 haben sie eigene Namen: die Werte
der Urlaubsplätze des älteren Formats (`hmN`, mit der Platznummer `N`), die
Warmwasser-Werte des variablen Tarifs, der Warmwasser-Sollwert eines
Raumreglers (vorher wie die gemessene Warmwassertemperatur benannt) und auf
Spanisch, Französisch, Italienisch und Portugiesisch die aktive
Wärmequelle eines Hybridsystems (vorher wie „Wärmeerzeuger aktiv“). Eine
Neuinstallation vergibt die Entitäts-IDs dieser Namen. Beim ersten Start nach
dem Update ändere ich eine Entitäts-ID, die Home Assistant aus dem alten Namen
gebildet hat, einmal auf die neue, bevor die Entitäten hinzugefügt werden und
nur, wenn sie frei ist (die genaue Regel steht bei den
[älteren Urlaubsformaten](legacy-holidays.md)). Ohne Nummer wechseln nur die
Werte der Urlaubsplätze, die anderen nur von einer nummerierten Entitäts-ID.

Außerdem habe ich drei Übersetzungen korrigiert, die zwei verschiedenen
Werten denselben Namen gaben: auf Französisch und Schwedisch die
Fortlufttemperatur (französisch „Température de l'air rejeté“, schwedisch
„Avluftstemperatur“; die Abluft bleibt „air extrait“ und „Frånluft“) und auf
Französisch und Italienisch den leisen Betrieb, der wie der Flüstermodus hieß.
Eine Neuinstallation gibt diesen Werten und Steuerungen eigene Entitäts-IDs.
Eine bestehende Installation behält ihre Entitäts-IDs: Die freie Entitäts-ID
wäre die des anderen Werts, und eine Automation würde dann unbemerkt einen
anderen Wert ansprechen.

## Terminology references / Begriffszuordnung

The names above describe the same resource in both languages.

- The six hybrid paths belong to the hybrid heat-source resource.
  `outdoorStatus` reports `connected` or `notConnected`.
  “Outdoor status” therefore describes the outdoor-unit connection.
  The reminder resources refer to reminders to update energy prices.
- `cooling/temperatureLevels/on` is a numeric temperature resource. Its label
  must not imply an on/off control. `suWiThreshold` and
  `suWiCoolingThreshold` are the outdoor-temperature thresholds for stopping
  heating and starting cooling. `cooling/outdoorThreshold` is the cooling
  threshold of the cooling settings and is named like them.
- The pool, solar, energy-tariff, low-noise, season-optimizer and ventilation
  names follow their respective path contexts.
- The RRC away temperature identifies the away-mode temperature. WDDW2 sensor
  resources distinguish casing-air, exhaust-gas and heat-exchanger
  temperatures. The box air temperature refers to the appliance casing.
- WDDW2 `monitorValues` contains collected readings. The plural name
  deliberately identifies a collection. A translated name does not prove that
  this resource is a scalar sensor. Its response shape and extraction belong
  to P03.
- I rechecked the 46 text pairs T001 to T046. The mapping
  `eco = Eco+`, `low = Eco`, `high = Comfort / Komfort` remains correct.
  “Sole ansaugen” describes English “Brine draw”. Regeneration-code casing is
  handled by P04 in this beta. T047 to T049 remain unchanged.

## Validation / Prüfung

I ran 1,727 automated test cases, including six new cases for path context
and real HA platform reloads in both system-language directions.
Combined line and branch coverage is 96.70%. Ruff, formatting and strict
Mypy passed. The 29 original name rows were evaluated in DE and EN;
all 398 JSON keys, placeholders and the English source catalog agree.

The HA reload tests retain custom names, registry IDs, entity IDs,
user-disabled entries and the start counter's identity and state class.
The full suite also includes the existing Recorder tests.

I also checked the actual HA 2026.10.1 frontend (20260930.3) in Microsoft Edge,
using an isolated local instance and synthetic PointT resources:

| System language | Profile language | Generated names and circuit choices | Holiday dialog and Comfort option |
|---|---|---|---|
| German | English | German | English |
| English | German | English | German |

Both browser runs retained the same registry IDs, entity IDs, custom name
“Mein Wohnzimmer” and user-disabled entity. The date and minute clock remained
beside each other; the existing-period delete button was visible. I inspected
the screenshots as well as the actual fields and registry entries.

Ich habe beide Sprachkombinationen im tatsächlichen HA-Frontend mit
synthetischen Daten geprüft. Eigene Namen, IDs und die Deaktivierung blieben
erhalten. Der Urlaubsdialog behält Datum und Uhrzeit nebeneinander und den
Löschbutton. Diese Prüfung ersetzt keinen Test an der realen Heizungsanlage.
P02 ist in v0.8.2-beta.5 enthalten. Eine Installation auf der realen Anlage
wurde für diese Prüfung nicht vorgenommen.

## HA sources / HA-Quellen

- [Entity-platform translations, HA 2026.10.1](https://github.com/home-assistant/core/blob/2026.10.1/homeassistant/helpers/entity_platform.py):
  `async_load_translations` uses `hass.config.language`.
- [Entity names](https://github.com/home-assistant/core/blob/2026.10.1/homeassistant/helpers/entity.py):
  `name` and `_name_internal` select the provided/translated name.
- [Entity registry](https://github.com/home-assistant/core/blob/2026.10.1/homeassistant/helpers/entity_registry.py):
  stored original names, user overrides and stable entity identity.
