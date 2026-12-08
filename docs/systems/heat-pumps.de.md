# Wärmepumpen von Bosch und Buderus in Home Assistant: was funktioniert?

**Kurz gesagt:** Ja. Wärmepumpen wie Buderus Logatherm WLW176i, WLW186i,
WLW196i und WLW MB AR, Bosch Compress 5800i AW, 6000 AWM und 7800i LW und
Junkers Supraeco T zeigen ihre Temperaturen, Energie und Störungen in Home
Assistant und werden über die Cloud deiner App bedient. Dazu berechnet die
Integration die aktuelle Leistungszahl, Arbeitszahlen und jede Abtauung und
kann die eigenen Aufzeichnungen der Wärmepumpe in die Langzeitstatistik
übernehmen.

## Was du bekommst

| | Cloud | Lokal (K40/K40RF, iCom) |
| --- | --- | --- |
| Temperaturen, Druck, Starts, Betriebsstunden, Energiezähler | ✓ | ✓ häufiger aktualisiert |
| Kältekreis, Pumpen und interne Signale | – | ✓ K40/K40RF |
| Heizkreise und Warmwasser: Betriebsarten, Sollwerte, Extra-Warmwasser | ✓ | ✓ nur iCom |
| Urlaube und Zeitprogramme | ✓ | – |
| Anlagenaufzeichnung je Tag, Monat und Jahr | ✓ | ✓ K40/K40RF |
| Aktuelle Leistungszahl (berechnet) | – | ✓ nur K40/K40RF, braucht den Wert der Wärmeleistung aus seiner Signalliste |
| Arbeitszahlen und Abtauungen (berechnet) | ✓ | ✓ |

- **Aktuelle Leistungszahl:** Wärmeleistung geteilt durch die elektrische
  Leistung, solange der Verdichter läuft; unbekannt, solange die Wärmepumpe
  abtaut und solange der Verdichter steht oder gerade gestartet ist.
- **Arbeitszahlen:** heute, gestern, dieser und der vorige Monat, dieses und
  das vorige Jahr und seit Inbetriebnahme, gesamt und je Modus.
- **Abtauungen:** nur bei Wärmepumpen, die abtauen, etwa
  Luft-Wasser-Wärmepumpen, nie bei Sole-Wasser-Wärmepumpen: ob gerade abgetaut
  wird, und ein Ereignis je beendeter Abtauung mit Dauer, entnommener Wärme und
  Strom.
- **Aufzeichnungen:** Zeitraum-Entitäten für gestern, den vorigen Monat und das
  vorige Jahr sowie den laufenden Monat und das laufende Jahr; die Stundenwerte
  lassen sich in die Langzeitstatistik übernehmen (standardmäßig aus, **Konfigurieren → Anlagenaufzeichnung**).
- **Energie-Dashboard:** die Stromzähler als einzelne Geräte, die Wärmezähler
  und berechnete Netto-Wärmezähler ohne die Abtau-Einbrüche.

Heizkreise bekommen zusätzlich Heizkurve, Raumeinfluss und
Regelungsart als Einstellungen, wo das Gateway sie als schreibbar meldet.

## Was du brauchst

- Ein Gateway: ein Internetmodul MX300 oder MX400 (K30/K40-Gateways) oder ein
  iCom-Gateway.
- Die SingleKey ID der App, mit der die Wärmepumpe verbunden ist (für nur
  lokalen Zugang nicht nötig).
- Für die lokalen Werte: ein K40/K40RF-Gateway mit Firmware 15.00.01 oder neuer
  oder ein iCom-Gateway mit seinen Passwörtern.

## Einrichten

1. Installiere die Integration und füge sie hinzu, mit **Cloud und lokaler Zugang**,
   wo dein Gateway das erlaubt, sonst mit **Cloud-Zugang**.
2. Melde dich mit der SingleKey ID deiner App an und wähle die Gateways aus.
3. Richte den lokalen Zugang ein: [K40/K40RF](mx400-k40.de.md) oder
   [iCom](km200-icom.de.md).
4. Schalte bei Bedarf die Übernahme unter **Konfigurieren → Anlagenaufzeichnung**
   ein und trage die Zähler im Energie-Dashboard ein.

## Läuft mit

Von Nutzern gemeldet (Einzelheiten unter [bestätigte
Installationen](../confirmed-installations.de.md)):

- Buderus Logatherm WLW176i und WLW186i (MX400, K40RF): Werte, Bedienung von
  Heizung und Warmwasser, Urlaube, Energiezähler, lokaler Zugang.
- Buderus Logatherm WLW196i AR, Split-Wärmepumpe (MX300, K30): Werte, Urlaube
  (nur lesend).
- Buderus Logatherm WLW MB-7 AR in einer Hybridanlage (MX400): Werte über die
  Cloud und den lokalen Zugang.
- Bosch Compress 5800i AW (K40RF): Werte über die Cloud und lokal, Kältekreis,
  Lüftungsgerät und die berechnete Umweltenergie, auf die letzte Stelle gleich
  der eigenen Rechnung des Meldenden.
- Bosch Compress 6000 AWM (iCom-IP-Modul): Energieaufzeichnungen, bis auf die
  Rundung gleich der App.
- Bosch Compress 7800i LW, Sole-Wasser-Wärmepumpe (K40RF): Soletemperaturen,
  Warmwasser, Energiezähler, lokaler Zugang.
- Junkers Supraeco T (STM 120-2), Sole-Wasser-Wärmepumpe (iCom-Gateway):
  grundlegende Werte über die Cloud und lokaler Zugang.
- Buderus Logamax plus GB172i.2, Hybridanlage mit Wärmepumpe WLW MB 5 AR
  (MX300): Arbeitszahl seit Inbetriebnahme sowie eigene Wärme und eigener Strom
  der Wärmepumpe.

## Häufige Fragen

### Warum gibt es keine aktuelle Leistungszahl?

Sie braucht den Wert der Wärmeleistung aus der Signalliste des lokalen Zugangs
eines K40/K40RF. Ohne ihn (nur Cloud oder ein iCom-Gateway) gibt es keine
aktuelle Leistungszahl; die Arbeitszahlen funktionieren mit den Zählern der
Cloud.

### Warum fällt der Wärmezähler beim Abtauen?

Beim Abtauen holt die Wärmepumpe Wärme aus Heizung oder Warmwasser zurück,
deshalb fällt der Zähler der erzeugten Wärme kurz. Die berechneten
Netto-Wärmezähler (standardmäßig deaktiviert) liefern dieselben Werte ohne die
Einbrüche.

### Welche Entitäten gehören ins Energie-Dashboard?

Der Strom der Wärmepumpe als einzelnes Gerät, nicht als zweite Netzquelle.
Verwende entweder die Zähler-Entitäten oder die übernommene Statistik der
Aufzeichnungen, nicht beides.

## Mehr dazu

- [Berechnete Werte](../calculated-values.de.md): Leistungszahl, Arbeitszahlen,
  Abtauungen
- [Anlagenaufzeichnung](../recordings.de.md)
- [Entitätenkatalog](../entities.de.md) und
  [Energie-Dashboard](../entities.de.md#energy-dashboard)
- [Heizungsbedienung](../heating-controls.md)
