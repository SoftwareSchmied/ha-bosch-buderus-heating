# Gas- und Ölkessel in Home Assistant: was funktioniert?

**Kurz gesagt:** Ja. Gas- und Ölkessel wie Buderus Logamax plus GB172, GB172i.2
und GBH192i.2 und Logano plus GB212 funktionieren hinter einem Internetmodul
MX300/MX400, einem K30/K40-Gateway, einem iCom-Gateway wie dem KM200 oder einem
Raumregler TC100.2. Du bekommst Brenner, Temperaturen, Warmwasser, Heizkreise,
Störungen und Energie, bedient über die Cloud deiner App, und hinter einem
K40/K40RF- oder iCom-Gateway auch lokal gelesen.

## Was du bekommst

| | Cloud | Lokal (K40/K40RF, iCom) |
| --- | --- | --- |
| Vor- und Rücklauftemperatur, Anlagendruck, Modulation, Wärmeerzeuger aktiv, Starts | ✓ | ✓ |
| Heizkreise und Warmwasser: Betriebsarten, Sollwerte, Boost | ✓ | ✓ nur iCom |
| Urlaube und Zeitprogramme | ✓ | – |
| Störungen und Meldungen | ✓ | ✓ |
| Energiezähler | ✓ | ✓ je nach Modell |

Wo ein K30/K40-Gateway die Brennerenergie und die erzeugte Wärme zählt,
berechnet die Integration einen Kesselwirkungsgrad je Zeitraum (erwartet,
ungetestet an einem echten Kessel); Hybridanlagen bekommen keinen, weil ihre
Zähler die Wärme der Wärmepumpe enthalten. Meldet ein Gerät nur seine aktuelle
Leistung und keinen Zähler, ergänzt die Integration eine Energieschätzung aus
dieser Leistung.

## Was du brauchst

- Ein Gateway: MX300/MX400, K30/K40, ein iCom-Gateway (KM200, KM100, KM50, IP
  inside, MB LAN 2/LANi) oder ein Raumregler der Plattform RRC 2.0 wie der
  TC100.2.
- Die SingleKey ID der App, mit der der Kessel verbunden ist (ein iCom-Gateway
  funktioniert auch ohne Cloud-Konto).
- Für die lokalen Werte: ein K40/K40RF-Gateway mit Firmware 15.00.01 oder neuer
  oder ein iCom-Gateway mit seinen Passwörtern.

## Einrichten

1. Installiere die Integration und füge sie mit **Cloud und lokaler Zugang**
   hinzu, wo dein Gateway das erlaubt, sonst mit **Cloud-Zugang**.
2. Melde dich mit der SingleKey ID deiner App an und wähle die Gateways aus.
3. Richte den lokalen Zugang ein: [K40/K40RF](mx400-k40.de.md) oder
   [iCom](km200-icom.de.md).

## Läuft mit

Von Nutzern gemeldet (Einzelheiten unter [bestätigte
Installationen](../confirmed-installations.de.md)):

- Buderus Logamax plus GB172 (Logaplus M GB172), wandhängender
  Gas-Brennwertkessel mit Logamatic RC310, KM200 und MX400: Werte über die
  Cloud und lokal, der lokale Zugang mit dem KM200 sowie Boost und geänderte
  Temperaturen.
- Buderus Logamax plus GBH192i.2 (GBH192i.2-25 H) mit MX300: Werte,
  Energiezähler, Warmwasser, Störungen, Urlaube (nur lesend).
- Buderus Logamax plus GB172i.2 in einer Hybridanlage mit MX300: Werte,
  Hybrid-Strategie und Energiepreise (nur lesend), Schreiben des Strompreises.
- Buderus Logano plus GB212 (GB212-22 H), bodenstehender Gas-Brennwertkessel
  mit TC100.2 (fünf Zonen): Werte, Störungen, der Startzähler, die Zonen des
  Raumreglers, Warmwasser-Betriebsart, Boost und Abwesenheitsmodus.
- Buderus Logano G125 BE, Ölkessel: der Startzähler (mit einer eigenen
  Korrektur des Meldenden).

## Häufige Fragen

### Welche Entität ist das Gas im Energie-Dashboard?

Trage nur eine Gasquelle ein: **… – Brenner**, wo die Energiezähler einen
Brenneranteil melden, sonst **Energie (geschätzt aus aktueller Leistung)**. Der
Hilfsstrom des Kessels ist Strom, höchstens ein einzelnes Gerät.

### Kann ich einen Kessel lokal lesen?

Ja, hinter einem K40/K40RF-Gateway mit Firmware 15.00.01 oder neuer oder einem
iCom-Gateway wie dem KM200, das auch Änderungen lokal annimmt. Ein Raumregler
TC100.2 und ein K30/K30RF-Gateway laufen nur über die Cloud.

### Wie werden Störungscodes angezeigt?

Störungen erscheinen mit ihrem Code und bei geprüften Codes mit einer kurzen
Zusammenfassung; bei anderen Codes mit einem Link zur offiziellen
Fehlercode-Suche. Maßgeblich bleibt die Anzeige am Gerät.

## Mehr dazu

- [Störungen und Meldungen](../faults.de.md)
- [Kesselwirkungsgrad](../calculated-values.de.md#kesselwirkungsgrad-k30k40) und
  [Energie-Dashboard](../entities.de.md#energy-dashboard)
- [Startzähler](../start-counters.de.md)
- [Heizungsbedienung](../heating-controls.md)
- [Bosch-Smart-Home-Thermostate](../bosch-smart-home.de.md) an einem Kessel mit iCom-Gateway
