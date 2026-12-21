# Gerätefamilien

Diese Seite gibt einen Überblick über die Gerätefamilien, die die Integration
unterstützt, und verweist auf ihre ausführlichen Beschreibungen. Was an einer
bestimmten Anlage verfügbar ist, hängt von den Ressourcen ab, die ihr Konto,
Gateway und Regler melden; fehlende Fähigkeiten werden einfach ausgelassen.

| Familie | Zugang | Zeigt | Bedient | Einzelheiten |
| --- | --- | --- | --- | --- |
| Heizungsanlagen mit Internetmodulen MX300/MX400 oder Connect-Keys K30/K40 (Gateways K30/K40) (Wärmepumpen, Gas-Brennwertkessel) | Cloud; Gateways K40/K40RF und iCom auch lokal (iCom auch ohne Cloud-Konto) | Heizkreise, Warmwasser, Wärmeerzeuger, Energie- und Startzähler, Störungen, Zeitprogramme | Betriebsart und Sollwerte der Heizkreise, Warmwasserbetriebsart und Extra-Warmwasser, Urlaub, vorhandene Schaltpunkte der Zeitprogramme | [Heizungsbedienung](heating-controls.md), [Warmwasser](pointt-hot-water.md), [Störungen](faults.de.md), [Urlaub](holiday-periods.de.md) |
| Raumregler und Zonen (Plattform RRC 2.0, zum Beispiel TC100.2 und CT200) | Nur Cloud, kein lokaler Zugang | Temperaturen und Zustände der Zonen, Programme; Funkgeräte mit schwacher Batterie, Signal und Firmware | Betriebsart der Zone, manueller Sollwert, Programmauswahl, vorhandene Schaltpunkte; nichts an Funkgeräten | [Zonenbedienung](zone-controls.md), [Zonen der Raumregler](rrc-zones-and-schedules.md) |
| WDDW2-Geräte | Cloud | Werte des Wärmeerzeugers, Startzähler, Sicherheitstemperatur | Urlaubsmodus; Betriebsart, Hand-Sollwert, Boost und Zirkulation standardmäßig aktiviert; Gerät ein/aus, Verbrühschutz und Einheitensystem standardmäßig deaktiviert; erwartet, ungetestet | [WDDW2-Typen](wddw2-types.md) |
| Wasserenthärter WE800i | Cloud | Salzstand, Weichwasser, Durchfluss, Regeneration | Vier Bedienelemente: Salz-Warnschwelle und Urlaubsmodus standardmäßig aktiviert, Regeneration planen und starten deaktiviert | [Wasserenthärter](water-softener.md) |
| Warmwasserbereiter (Midea/RWH) | Cloud, bei der Einrichtung ausgewählt | Temperaturen und Zustand | Betriebsart und Zieltemperatur | [Warmwasserbereiter](bacon-water-heaters.md) |
| Klimageräte (Climate Series) | Cloud, bei der Einrichtung ausgewählt | Temperaturen und Zustand | Ein/Aus, Betriebsart, Zieltemperatur und die Lüftereinstellungen, die das Gerät meldet | [Klimageräte](bacon-air-conditioners.md) |
| Klimageräte an einem PointT-Gateway (Gerätetyp `rac`; Midea, Sharp) | Cloud | Raumtemperatur und Zustand | Ein/Aus, Betriebsart, Zieltemperatur, Lüfter, Lamellen, Eco, Zusatzfunktionen, Timer und Einstellungen des Zeitprogramms; Solarbetrieb standardmäßig deaktiviert; erwartet, ungetestet | [Klimageräte an einem PointT-Gateway](pointt-air-conditioners.md) |
| Luftreiniger (sieben Familien) | Cloud, bei der Einrichtung ausgewählt | Luftqualität und Filterzustand | Ein/Aus, Voreinstellungen und Lüfterstufen, die das Gerät meldet | [Luftreiniger](bacon-air-purifiers.md) |
| Luftentfeuchter (Dry 4000i/6000i/8000i) | Cloud, bei der Einrichtung ausgewählt | Luftfeuchte und Zustand | Ein/Aus, Betriebsart, Zielfeuchte, Schaltzeiten und Ende der Wäschetrocknung, die das Gerät meldet | [Luftentfeuchter](bacon-dehumidifiers.md) |
| Wasserenthärter (Aqua 4000 S/5000 S/8000 S, Logawater 400/500/800i, Water Softener Series) | Cloud, bei der Einrichtung ausgewählt | Salzstand, Salzmangel, Weichwasser, Durchfluss, Wasserverbrauch, Regeneration | Urlaubsmodus und Salz-Warnschwelle; Tage bis zur geplanten Regeneration und Regeneration starten standardmäßig deaktiviert; wo das Gerät sie als schreibbar deklariert (erwartet, ungetestet) | [Wasserenthärter](bacon-water-softeners.md) |
| Wallboxen | Cloud | Ladezustand, Energie, begrenzende Quelle, externer Zähler | Start/Pause, Ladestrom, Boost, Ladestrategie und Ladebetriebsart standardmäßig aktiviert; Lastmanagement, Phasengrenzen, Sperre, Anzeigename, Preise und Solar-Zuschuss standardmäßig deaktiviert; erwartet, an einer echten Wallbox ungetestet | [Wallboxen](pointt-wallboxes.md) |

Der Cloud-Zugang meldet sich mit einem Konto der App von Bosch oder Buderus
an. Der lokale Zugang erkennt Gateways K40/K40RF von Bosch, Buderus, IVT,
Vulcano und Worcester; iCom-Gateways funktionieren lokal bei jeder Marke, die
sie verwendet. Zum lokalen Zugang und seiner geprüften Firmware siehe
[Unterstützte Systeme](compatibility.de.md).

Das [Ressourceninventar](resource-inventory.md) führt jedes Pfadmodell mit
seiner Einordnung auf. Ein dort aufgeführter Pfad ergibt für sich allein
weder eine Entität noch ein Bedienelement; die
[Ressourcenverträge](resource-contracts.md) beschreiben die Regeln.
