# Bestätigte Installationen

Diese Seite führt die Wärmeerzeuger auf, an denen die Integration getestet
wurde, nach Berichten von Nutzern, zusammen mit den Funktionen, die sie
bestätigt haben. Sie enthält nur, was tatsächlich gemeldet wurde, und ist
nicht stärker formuliert als der Bericht selbst. Eine nicht aufgeführte
Funktion wurde nicht gemeldet; das heißt nicht, dass sie nicht funktioniert.

Jede Tabelle gibt einen kurzen Überblick. Die Details darunter nennen alle
bestätigten Funktionen und wo sie gemeldet wurden.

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

Zuletzt aktualisiert: 2026-12-18.

## Getestete Wärmeerzeuger

| Modell | Art | Regler | Gateway | Bestätigt |
|---|---|---|---|---|
| [Bosch Compress 5800i AW](#bosch-compress-5800i-aw) | Luft-Wasser-Wärmepumpe | CR 20 RF | K40RF | Werte, lokaler Zugang, Energie, Lüftung |
| [Bosch Compress 6000 AWM](#bosch-compress-6000-awm) | Luft-Wasser-Wärmepumpe | – | iCom-IP-Modul | Energie-Aufzeichnungen |
| [Bosch Compress 6800i AW](#bosch-compress-6800i-aw) | Luft-Wasser-Wärmepumpe | UI 800 | K40RF | Werte, lokaler Zugang, Silent-Modus, Temperaturen |
| [Bosch Compress 7800i LW](#bosch-compress-7800i-lw) | Sole-Wasser-Wärmepumpe | – | K40RF | Werte, lokaler Zugang, Energie |
| [Buderus Logatherm WLW176i](#buderus-logatherm-wlw176i) | Luft-Wasser-Wärmepumpe | BC400 | MX400 (K40RF) | Werte, Bedienung, Störungen, Betrieb ohne Cloud |
| [Buderus Logatherm WLW186i](#buderus-logatherm-wlw186i) | Luft-Wasser-Wärmepumpe | BC400 | MX400 (K40RF) | Werte, Heizung und Warmwasser bedienen, lokaler Zugang |
| [Buderus Logatherm WLW196i](#buderus-logatherm-wlw196i) | Luft-Wasser-Wärmepumpe | – | MX300 (K30) | Werte, Urlaub, Taupunkt |
| [Buderus Logatherm WLW MB AR](#buderus-logatherm-wlw-mb-ar) | Wärmepumpe in einer Hybridanlage | BC400-FO, RC220 | MX400 (K40) | Werte, lokaler Zugang |
| [Buderus Logamax plus GB172](#buderus-logamax-plus-gb172) | Gas-Brennwertkessel | RC310 | KM200, MX400 (K40RF) | Werte, lokaler Zugang, Boost, Temperaturen |
| [Buderus Logamax plus GB172i.2](#buderus-logamax-plus-gb172i2) | Hybridanlage | – | MX300 | Werte, Hybrid-Preise, Energie |
| [Buderus Logamax plus GBH192i.2](#buderus-logamax-plus-gbh192i2) | Gas-Brennwertkessel | – | MX300 | Werte, Energie, Warmwasser, Störungen |
| [Buderus Logano plus GB212](#buderus-logano-plus-gb212) | Gas-Brennwertkessel | TC100.2, RC310 | eingebautes WLAN, KM200 | Werte, Zonen, Warmwasser, lokaler Zugang |
| [Buderus Logano G125 BE](#buderus-logano-g125-be) | Ölkessel | – | KM200 | Startzähler, Urlaub |
| [Buderus Gaskessel mit MC110](#buderus-gaskessel-mit-mc110) | Gaskessel | – | iCom-Gateway | Werte, lokaler Zugang, Warmwasser, Energie |
| [Buderus Gas-Brennwertkessel mit Solar](#buderus-gas-brennwertkessel-mit-solar) | Gas-Brennwertkessel | – | MX300 (K30) | Werte des Solarkreises |
| [IVT Geo 600](#ivt-geo-600) | Sole-Wasser-Wärmepumpe | – | K40RF | lokaler Zugang, Werte |
| [Junkers Supraeco T](#junkers-supraeco-t) | Sole-Wasser-Wärmepumpe | HPC400 | iCom-Gateway | Werte, lokaler Zugang |

„–“ heißt: im Bericht nicht angegeben.

### Bosch Compress 5800i AW

- **Varianten:** CS5800iAW 12 E, Außeneinheit AW 12 OR-T
- **Art:** Luft-Wasser-Wärmepumpe (Monoblock, Heizen und Kühlen)
- **Regler:** Funk-Raumregler CR 20 RF
- **Gateway:** K40RF, Firmware 15.00.01
- **Bestätigt:** Werte (Cloud und lokal; Temperaturen, Anlagendruck, Starts,
  Betriebsstunden und Energiezähler mit einer zweiten Datenquelle verglichen),
  Werte des Kältekreises, Werte der Lüftungseinheit (Vent 5000 C),
  Batteriezustand des Funk-Raumreglers, lokaler Zugang, berechnete
  Umweltenergie (Heizen und Warmwasser stimmten bis zur letzten Stelle mit der
  eigenen Rechnung des Meldenden überein, die Summe ist beides plus die
  Kühlenergie), die Auswahl der Lüftungsbetriebsart erscheint und zeigt
  dieselbe Betriebsart wie der Lüftungssensor (Umschalten der Betriebsart noch
  nicht gemeldet)
- **Außerdem gemeldet:** Energiezähler mit der Außeneinheit AW 12 OR-T
  (gemeldet von michote in #161)

### Bosch Compress 6000 AWM

- **Art:** Luft-Wasser-Wärmepumpe
- **Gateway:** iCom-IP-Modul (iCom_Low_NSC_v1, Software 04.08.02)
- **Bestätigt:** Energieaufzeichnungen (gemeldet von albinnsa: die erzeugte
  Wärme und der Strom von gestern, diesem Monat und diesem Jahr stimmten bis
  auf die Rundung mit der App des Herstellers überein, zum Beispiel 40,17
  gegenüber 40,2 kWh Wärme und 15,07 gegenüber 15,1 kWh Strom gestern; bei
  einem späteren Vergleich lagen auch die Wärme von gestern, vom Vormonat und
  vom Vorjahr und der Strom von gestern und vom Vormonat nahe an der App, zum
  Beispiel 7479,14 gegenüber 7479,1 kWh Wärme im letzten Jahr)

### Bosch Compress 6800i AW

- **Varianten:** CS6800iAW 12 E mit der Außeneinheit AW 7 OR, CS6800iAW 12 M
  mit der Außeneinheit AW 12 OR-T
- **Art:** Luft-Wasser-Wärmepumpe
- **Regler:** UI 800
- **Gateway:** K40RF, Firmware 15.00.01 und 16.00.01
- **Bestätigt:** Werte über die Cloud und den lokalen Zugang, der Silent-Modus
  und geänderte Temperaturen, in der App des Herstellers geprüft (gemeldet von
  chuaatsenior in Diskussion #111; mit Firmware 16.00.01 bietet das Gateway
  nur noch den Schalter des Silent-Modus an, nicht mehr seine
  Leistungsreduzierung und seine Start- und Endzeit); Werte über den lokalen
  Zugang (gemeldet von T4s-H4g in #169)

### Bosch Compress 7800i LW

- **Varianten:** CS7800iLW 8 F
- **Art:** Sole-Wasser-Wärmepumpe
- **Gateway:** K40RF, Firmware 15.00.01
- **Bestätigt:** Werte (Cloud und lokal), Soletemperaturen, Warmwasser,
  Energiezähler, Leistung von Verdichter und elektrischem Zuheizer, lokaler
  Zugang

### Buderus Logatherm WLW176i

- **Varianten:** WLW176i-12 TP70, Außeneinheit WLW-10 MB AR
- **Art:** Luft-Wasser-Wärmepumpe (Monoblock)
- **Regler:** Logamatic BC400
- **Gateway:** MX400 (K40RF)
- **Bestätigt:** Werte, Heiz-Sollwert, Warmwasserbetriebsart, Urlaub,
  Zeitprogramme (nur lesend), Störungen und Meldungen, Energiezähler, lokaler
  Zugang, Betrieb ohne Cloud

### Buderus Logatherm WLW186i

- **Varianten:** WLW186i-12 TP70, WLW186i-12 TP70 W, WLW186i-12 E
- **Art:** Luft-Wasser-Wärmepumpe (Monoblock)
- **Regler:** Logamatic BC400, auch mit einem Raumregler RC120 RF
- **Gateway:** MX400 (K40RF), auch mit Firmware 16.00.01
- **Bestätigt:** Werte, Heizungsbedienung (einschließlich eines zweiten
  Heizkreises; der Raum-Sollwert auch mit Firmware 16.00.01 über die Cloud,
  gemeldet von rainers-git in Diskussion #81 und in der App des Herstellers
  geprüft), Warmwasser-Temperaturstufen, Zeitprogramme (nur lesend),
  Änderungen am Warmwasser-Zeitprogramm (WLW186i-12 E), lokaler Zugang
- **Außerdem gemeldet:** nur lokaler Zugang, mit einem Raumregler RC120 RF
  (gemeldet von lalavtata-rgb in #168)

### Buderus Logatherm WLW196i

- **Varianten:** WLW196i AR
- **Art:** Luft-Wasser-Wärmepumpe (Split)
- **Gateway:** MX300 (K30)
- **Bestätigt:** Werte, Urlaub (nur lesend), der berechnete Taupunkt des
  Heizkreises (gemeldet von haddung in #17: er stimmte mit der eigenen Rechnung
  des Meldenden überein)

### Buderus Logatherm WLW MB AR

- **Varianten:** WLW MB-7 AR
- **Art:** Luft-Wasser-Wärmepumpe in einer Hybridanlage mit einem
  Hybridmanager Logamatic HM200.2, zweiter Wärmeerzeuger nicht angegeben
- **Regler:** BC400-FO, RC220
- **Gateway:** MX400 (K40), Firmware 16.00.01
- **Bestätigt:** Werte über die Cloud und den lokalen Zugang (gemeldet von
  davehen in #150)

### Buderus Logamax plus GB172

- **Varianten:** Logaplus M GB172
- **Art:** Gas-Brennwertkessel, wandhängend
- **Regler:** Logamatic RC310
- **Gateway:** Logamatic web KM200 (iCom), MX400 (K40RF, Firmware 15.00.01)
- **Bestätigt:** Werte (Cloud und lokal), lokaler Zugang mit dem KM200
  (gemeldet von gejomo in Diskussion #81), Boost und geänderte Temperaturen
  (gemeldet von Elinea73 in Diskussion #81 und in der App des Herstellers
  geprüft)
- **Außerdem gemeldet:** der lokale Zugang mit dem KM200 ohne die Cloud:
  Heizkreis, Temperaturen, Modulation, Leistung und Betriebszeiten (gemeldet
  von Chrissieoda in #146)

### Buderus Logamax plus GB172i.2

- **Varianten:** Wärmepumpe WLW MB 5 AR
- **Art:** Hybridanlage (Gas-Brennwertkessel, Luft-Wasser-Wärmepumpe,
  Hybridmodul HYC25)
- **Gateway:** MX300
- **Bestätigt:** Werte, Hybrid-Regelungsstrategie und Energiepreise (nur
  lesend), Schreiben des Strompreises (gemeldet von markoox in #138: das
  Rücklesen und die App des Herstellers zeigen den geschriebenen Preis; die
  Strategie *Kostenoptimiert* wird richtig gelesen; die Einspeisevergütung
  wurde nicht getestet), Arbeitszahl seit Inbetriebnahme (3,01, passend zur
  eigenen Rechnung des Meldenden von etwa 3,0), Außeneinheit mit ihrer
  Softwareversion, die eigene Wärme der Wärmepumpe und der Verdichterstrom je
  Zeitraum (als plausibel gemeldet) und die aktive Wärmequelle als übersetzter
  Zustand, berechnete Umweltenergie (1.738 kWh, genau die eigene Wärme der
  Wärmepumpe abzüglich ihres Verdichterstroms, 2.608 − 870 kWh), die
  Wärmesensoren des Kessels nach dem Kessel benannt, Verdichterleistung über
  die Cloud (15 W bei Wärmepumpe im Standby; ein Wert während des Laufs wurde
  noch nicht gemeldet)

### Buderus Logamax plus GBH192i.2

- **Varianten:** GBH192i.2-25 H
- **Art:** Gas-Brennwertkessel, wandhängend
- **Gateway:** MX300
- **Bestätigt:** Werte, Energiezähler, Warmwasser, Störungen, Urlaub (nur
  lesend)

### Buderus Logano plus GB212

- **Varianten:** GB212-22 H, GB212-22
- **Art:** Gas-Brennwertkessel, bodenstehend
- **Regler:** Logamatic TC100.2 (fünf Zonen); RC310
- **Gateway:** eingebautes WLAN des TC100.2, Firmware 05.04.00; Logamatic web
  KM200 (iCom), Firmware 04.08.02
- **Bestätigt mit dem TC100.2:** Werte, Störungen und Meldungen,
  Firmware-Prüfung, Startzähler (gesamt), Zonen des Raumreglers (Sollwerte,
  Betriebsarten, Programmauswahl, vorübergehender Sollwert, Vorziehen des
  nächsten Schaltpunkts, Fenster-offen-Erkennung, Abwesenheiten),
  Warmwasserbetriebsart, Boost, Abwesenheitsmodus, Heizkörperthermostate
- **Bestätigt mit dem RC310 und dem KM200:** Werte über den lokalen Zugang
  ohne die Cloud, zum Beispiel Kesselleistung, Brennermodulation und
  -zustand, Vorlauftemperaturen und Warmwassertemperatur (gemeldet von
  p75hr7g7ys-art in #166)

### Buderus Logano G125 BE

- **Varianten:** G125 BE ECO-21
- **Art:** Ölkessel mit Brenner
- **Gateway:** Logamatic web KM200 (iCom), iCom-Cloud-Zugang
- **Bestätigt:** Startzähler (mit der eigenen Korrektur des Meldenden), Urlaub
  (gemeldet von CHLINDE in #149: der erneute Test von Anlegen eines Urlaubs,
  auch eines eintägigen, Bearbeiten und Löschen und eines Kalenders mit allen
  fünf belegten Urlauben funktionierte, und die Meldung, dass nur fünf Urlaube
  angelegt werden können, ist richtig)

### Buderus Gaskessel mit MC110

- **Varianten:** Modell nicht angegeben, Kesselregelung Logamatic MC110
- **Art:** Gaskessel
- **Gateway:** iCom-Gateway (iCom_Low_NSC_v1), Firmware 04.08.02
- **Bestätigt:** Cloud und lokaler Zugang gleichzeitig, Warmwasserbedienung,
  der Energieverlauf und seine Stundenwerte in der Langzeitstatistik, mit
  getrennten Statistiken für Heizung, Warmwasser und die Summe (gemeldet von
  rainerblum in #179; die Vollständigkeit des Verlaufs wurde noch geprüft)

### Buderus Gas-Brennwertkessel mit Solar

- **Varianten:** Modell nicht angegeben, mit Solarthermie
- **Art:** Gas-Brennwertkessel
- **Gateway:** MX300 (K30)
- **Bestätigt:** Werte des Solarkreises (Kollektortemperatur, Temperatur unten
  im Speicher, maximale Speichertemperatur, erreichte Höchsttemperatur,
  Pumpenmodulation, Solarertrag), auch nach Neustarts vorhanden (gemeldet von
  ph15ch in #48)

### IVT Geo 600

- **Varianten:** Geo 612C
- **Art:** Sole-Wasser-Wärmepumpe
- **Gateway:** K40RF, Firmware 15.00.01
- **Bestätigt:** Einrichtung und Werte über den lokalen Zugang (gemeldet von
  stalar in #132, mit Diagnosedaten in Diskussion #81)

### Junkers Supraeco T

- **Varianten:** STM 120-2
- **Art:** Sole-Wasser-Wärmepumpe
- **Regler:** HPC400
- **Gateway:** iCom-Gateway (iCom_Low_NSC_v1), Firmware 04.08.02
- **Bestätigt:** grundlegende Werte über die Cloud, lokaler Zugang (laut
  oliw78 in #157 sieht es bisher gut aus, nachdem das private Passwort mit der
  App IVT Anywhere am Gateway gesetzt worden war)

## Weitere Geräte

| Modell | Art | Gateway | Bestätigt |
|---|---|---|---|
| [Bosch Klimageräte](#bosch-klimageräte) | Klimagerät | Cloud-Konto | Verfügbarkeit, Raumtemperatur |
| [Bosch Dry 6000i](#bosch-dry-6000i) | Luftentfeuchter | Cloud-Konto | Bedienung |
| [Bosch Power Charge 7000i S](#bosch-power-charge-7000i-s) | Wallbox | Cloud-Konto | Ladeverlauf, Energiezähler |
| [Buderus Logawater Soft WE800i](#buderus-logawater-soft-we800i) | Wasserenthärter | WX100 | Werte, Zustand des Urlaubsmodus |
| [Buderus Funk-Raumzonen RT10RF/RC10RF](#buderus-funk-raumzonen-rt10rfrc10rf) | Raumthermostat-Zonen | MX400 (K40) | Werte, Zonen-Klima, Kindersicherung |

### Bosch Klimageräte

- **Modell:** nicht angegeben, zwei Geräte
- **Gateway:** Cloud-Konto (HomeCom Easy)
- **Bestätigt:** Verfügbarkeit und Raumtemperatur (gemeldet von mehball in
  #136: zwei Tage stabil, die Temperatur blieb sichtbar)

### Bosch Dry 6000i

- **Art:** Luftentfeuchter
- **Gateway:** Cloud-Konto
- **Bestätigt:** Bedienung (als funktionierend gemeldet, die getesteten
  Funktionen wurden nicht aufgeführt)

### Bosch Power Charge 7000i S

- **Art:** Wallbox, Software 5.3.0
- **Gateway:** Cloud-Konto
- **Bestätigt:** Ladeverlauf (gemeldet von n42net in Diskussion #111: die
  Energie des letzten Ladevorgangs und die Monatssumme aus dem Netz entsprechen
  dem Anstieg des Gesamtzählers der Wallbox, die Einheit ist kWh, die Zeiten
  der Ladevorgänge passen zur Ladezeit und zur Zeitzone; die monatliche
  Solarsumme zeigte 0,0, was ohne externen Zähler plausibel ist und nicht
  weiter geprüft wurde), Gesamtenergiezähler stimmt mit der App der Wallbox
  überein

### Buderus Logawater Soft WE800i

- **Art:** Wasserenthärter
- **Gateway:** WX100, Firmware 01.00.00
- **Bestätigt:** Werte (Salzstand, verfügbares Weichwasser, Durchfluss,
  Regenerationszustand, Zeit bis zur nächsten Regeneration, Salzmangel mit dem
  Standard-Schwellwert), Zustand des Urlaubsmodus; Bedienung nicht getestet

### Buderus Funk-Raumzonen RT10RF/RC10RF

- **Art:** Raumthermostat-Zonen einer Heizungsanlage (bis zu acht Zonen),
  Wärmeerzeuger nicht angegeben
- **Gateway:** MX400 (K40, Firmware 15.00.01)
- **Bestätigt:** Werte, Klimaentitäten beider Heizkreise (Sollwert und
  Betriebsart des Fußbodenkreises), Klimaentitäten der Zonen (laut Meldung
  anscheinend gut funktionierend), der Schalter der Kindersicherung und die
  Behandlung der Feuchte-Platzhalter (gemeldet von petergoris-netizen in #131)
