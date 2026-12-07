# Bestätigte Installationen

Diese Seite führt die Wärmeerzeuger auf, an denen die Integration getestet
wurde, nach Berichten von Nutzern, zusammen mit den Funktionen, die sie
bestätigt haben. Sie enthält nur, was tatsächlich gemeldet wurde, und ist
nicht stärker formuliert als der Bericht selbst. Eine nicht aufgeführte
Funktion wurde nicht gemeldet; das heißt nicht, dass sie nicht funktioniert.

Um deine Installation hinzuzufügen, poste sie bitte in der
[Feedback-Diskussion zu 0.9.x](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/111),
wenn du eine 0.9-Version nutzt (lass Home Assistant vorher einige Stunden
laufen und hänge die [Diagnosedaten](diagnostics.de.md#diagnosedaten-herunterladen)
an), oder für jede andere Version in
[Share your installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81).
Fehler meldest du bitte als
[Issues](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/new/choose);
lass Seriennummern, Gateway-IDs und Kontodaten aus deinem Beitrag heraus.

Danke an alle, die ihre Anlage und ihre Testergebnisse geteilt haben.

Zuletzt aktualisiert: 2026-11-30.

## Getestete Wärmeerzeuger

| Hersteller | Modell | Varianten | Art | Regler | Gateway / Internetmodul | Bestätigte Funktionen |
|---|---|---|---|---|---|---|
| Bosch | Compress 5800i AW | CS5800iAW 12 E | Luft-Wasser-Wärmepumpe (Monoblock, Heizen und Kühlen) | Funk-Raumregler CR 20 RF | K40RF, Firmware 15.00.01 | Werte (Cloud und lokal; Temperaturen, Anlagendruck, Starts, Betriebsstunden und Energiezähler mit einer zweiten Datenquelle verglichen), Werte des Kältekreises, Werte der Lüftungseinheit, Batteriezustand des Funk-Raumreglers, lokaler Zugang, berechnete Umweltenergie (0.9.2-beta.3: Heizen und Warmwasser stimmten bis zur letzten Stelle mit der eigenen Rechnung des Meldenden überein, die Summe ist beides plus die Kühlenergie), die Auswahl der Lüftungsbetriebsart erscheint und zeigt dieselbe Betriebsart wie der Lüftungssensor (Umschalten der Betriebsart noch nicht gemeldet) |
| Bosch | Compress 6000 AWM | – | Luft-Wasser-Wärmepumpe | – | iCom-IP-Modul (iCom_Low_NSC_v1, Software 04.08.02) | Energieaufzeichnungen (0.9.3-beta.7, gemeldet von albinnsa: die erzeugte Wärme und der Strom von gestern, diesem Monat und diesem Jahr stimmten bis auf die Rundung mit der App des Herstellers überein, zum Beispiel 40,17 gegenüber 40,2 kWh Wärme und 15,07 gegenüber 15,1 kWh Strom gestern; bei einem späteren Vergleich lagen auch die Wärme von gestern, vom Vormonat und vom Vorjahr und der Strom von gestern und vom Vormonat nahe an der App, zum Beispiel 7479,14 gegenüber 7479,1 kWh Wärme im letzten Jahr) |
| Bosch | Compress 7800i LW | CS7800iLW 8 F | Sole-Wasser-Wärmepumpe | – | K40RF, Firmware 15.00.01 | Werte (Cloud und lokal), Soletemperaturen, Warmwasser, Energiezähler, Leistung von Verdichter und elektrischem Zuheizer, lokaler Zugang |
| Buderus | Logatherm WLW176i | WLW176i-12 TP70, WLW-10 MB AR | Luft-Wasser-Wärmepumpe (Monoblock) | Logamatic BC400 | MX400, K40RF | Werte, Heiz-Sollwert, Warmwasserbetriebsart, Urlaub, Zeitprogramme (nur lesend), Störungen und Meldungen, Energiezähler, lokaler Zugang, Betrieb ohne Cloud |
| Buderus | Logatherm WLW186i | WLW186i-12 TP70, WLW186i-12 TP70 W, WLW186i-12 E | Luft-Wasser-Wärmepumpe (Monoblock) | Logamatic BC400 | MX400, K40RF (auch mit Firmware 16.00.01) | Werte, Heizungsbedienung (einschließlich eines zweiten Heizkreises; der Raum-Sollwert auch mit Firmware 16.00.01 über die Cloud, 0.9.2, gemeldet von rainers-git in Diskussion #81 und in der App des Herstellers geprüft), Warmwasser-Temperaturstufen, Zeitprogramme (nur lesend), Änderungen am Warmwasser-Zeitprogramm (WLW186i-12 E), lokaler Zugang |
| Buderus | Logatherm WLW196i | WLW196i AR | Luft-Wasser-Wärmepumpe (Split) | – | MX300, K30 | Werte, Urlaub (nur lesend) |
| Buderus | Logatherm WLW MB AR | WLW MB-7 AR | Luft-Wasser-Wärmepumpe in einer Hybridanlage mit einem Hybridmanager Logamatic HM200.2, zweiter Wärmeerzeuger nicht angegeben | BC400-FO, RC220 | MX400 (K40), Firmware 16.00.01 | Werte über die Cloud und den lokalen Zugang (0.9.2, gemeldet von davehen in #150) |
| Buderus | Logamax plus GB172 | Logaplus M GB172 | Gas-Brennwertkessel, wandhängend | Logamatic RC310 | Logamatic web KM200 (iCom), MX400 (K40RF, Firmware 15.00.01) | Werte (Cloud und lokal), lokaler Zugang mit dem KM200 (0.9.3-beta.5, gemeldet von gejomo in Diskussion #81), Boost und geänderte Temperaturen (0.9.2, gemeldet von Elinea73 in Diskussion #81 und in der App des Herstellers geprüft) |
| Buderus | Logamax plus GB172i.2 | WLW MB 5 AR (Wärmepumpe) | Hybridanlage (Gas-Brennwertkessel, Luft-Wasser-Wärmepumpe, Hybridmodul HYC25) | – | MX300 | Werte, Hybrid-Regelungsstrategie und Energiepreise (nur lesend), Schreiben des Strompreises (0.9.2, gemeldet von markoox in #138: das Rücklesen und die App des Herstellers zeigen den geschriebenen Preis; die Strategie *Kostenoptimiert* wird richtig gelesen; die Einspeisevergütung wurde nicht getestet), Leistungszahl seit Inbetriebnahme (0.9.3-beta.4: 3,01, passend zur eigenen Rechnung des Meldenden von etwa 3,0), Außeneinheit mit ihrer Softwareversion, die eigene Wärme der Wärmepumpe und der Verdichterstrom je Zeitraum (als plausibel gemeldet) und die aktive Wärmequelle als übersetzter Zustand (0.9.3-beta.7), berechnete Umweltenergie (0.9.3-beta.8: 1.738 kWh, genau die eigene Wärme der Wärmepumpe abzüglich ihres Verdichterstroms, 2.608 − 870 kWh), die Wärmesensoren des Kessels nach dem Kessel benannt, Verdichterleistung über die Cloud (0.9.3-beta.8: 15 W bei Wärmepumpe im Standby; ein Wert während des Laufs wurde noch nicht gemeldet) |
| Buderus | Logamax plus GBH192i.2 | GBH192i.2-25 H | Gas-Brennwertkessel, wandhängend | – | MX300 | Werte, Energiezähler, Warmwasser, Störungen, Urlaub (nur lesend) |
| Buderus | Logano plus GB212 | GB212-22 H | Gas-Brennwertkessel, bodenstehend | Logamatic TC100.2 (fünf Zonen) | eingebautes WLAN, Firmware 05.04.00 | Werte, Störungen und Meldungen, Firmware-Prüfung, Startzähler (gesamt), Zonen des Raumreglers (Sollwerte, Betriebsarten, Programmauswahl, vorübergehender Sollwert, Bearbeiten von Schaltpunkten, Sprung zum nächsten Schaltpunkt, Fenster-offen-Erkennung, Abwesenheiten), Warmwasserbetriebsart, Boost, Abwesenheitsmodus, Heizkörperthermostate |
| Buderus | Logano G125 BE | G125 BE ECO-21 | Ölkessel mit Brenner | – | – | Startzähler (mit der eigenen Korrektur des Meldenden) |
| Junkers | Supraeco T | STM 120-2 | Sole-Wasser-Wärmepumpe | HPC400 | iCom-Gateway (iCom_Low_NSC_v1), Firmware 04.08.02 | grundlegende Werte über die Cloud, lokaler Zugang (0.9.3-beta.8, gemeldet von oliw78 in #157 als bisher gut aussehend, nachdem das private Passwort mit der App IVT Anywhere am Gateway gesetzt worden war) |

„–“ heißt: im Bericht nicht angegeben.

## Weitere Geräte

| Hersteller | Modell | Art | Gateway / Internetmodul | Bestätigte Funktionen |
|---|---|---|---|---|
| Bosch | Klimageräte (Modell nicht angegeben, zwei Geräte) | Klimagerät | Cloud-Konto (HomeCom Easy) | Verfügbarkeit und Raumtemperatur (0.9.3-beta.1, gemeldet von mehball in #136: zwei Tage stabil, die Temperatur blieb sichtbar) |
| Bosch | Dry 6000i | Luftentfeuchter | Cloud-Konto | Bedienung (als funktionierend gemeldet, die getesteten Funktionen wurden nicht aufgeführt) |
| Bosch | Power Charge 7000i S | Wallbox, Software 5.3.0 | Cloud-Konto | Ladeverlauf (0.9.2-beta.3, gemeldet von n42net in Diskussion #111: die Energie des letzten Ladevorgangs und die Monatssumme aus dem Netz entsprechen dem Anstieg des Gesamtzählers der Wallbox, die Einheit ist kWh, die Zeiten der Ladevorgänge passen zur Ladezeit und zur Zeitzone; die monatliche Solarsumme zeigte 0,0, was ohne externen Zähler plausibel ist und nicht weiter geprüft wurde), Gesamtenergiezähler stimmt mit der App der Wallbox überein |
| Buderus | Logamatic web KM200 | iCom-Gateway einer Heizungsanlage, Wärmeerzeuger nicht angegeben | iCom-Cloud-Zugang | Urlaub (0.9.3-beta.7, gemeldet von CHLINDE in #149: der erneute Test von Anlegen eines Urlaubs, auch eines eintägigen, Bearbeiten und Löschen und eines Kalenders mit allen fünf belegten Urlauben funktionierte, und die Meldung, dass nur fünf Urlaube angelegt werden können, ist richtig) |
| Buderus | Logawater Soft WE800i | Wasserenthärter | WX100, Firmware 01.00.00 | Werte (Salzstand, verfügbares Weichwasser, Durchfluss, Regenerationszustand, Zeit bis zur nächsten Regeneration, Salzmangel mit dem Standard-Schwellwert), Zustand des Urlaubsmodus; Bedienung nicht getestet |
| Buderus | Funk-Raumzonen RT10RF/RC10RF | Raumthermostat-Zonen einer Heizungsanlage (bis zu acht Zonen), Wärmeerzeuger nicht angegeben | MX400 (K40, Firmware 15.00.01) | Werte, Klimaentitäten beider Heizkreise (Sollwert und Betriebsart des Fußbodenkreises), Klimaentitäten der Zonen (mit 0.9.2-beta.2, gemeldet als scheinbar gut funktionierend), der Schalter der Kindersicherung und die Behandlung der Feuchte-Platzhalter (0.9.3-beta.1, gemeldet von petergoris-netizen in #131) |
