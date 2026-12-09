# Bosch-Smart-Home-Thermostate und der Heizkreis

Die Bosch-Smart-Home-App kann mit einem Kessel von Buderus oder Bosch hinter
einem iCom-Gateway (zum Beispiel einem KM200) zusammenarbeiten: Ihre
Heizkörperthermostate passen dann den Heizkreis 1 an. Die App zeigt das als
Kooperation mit Buderus und bietet zwei Schalter an:

- **Komfortwärme** passt die Temperatur des Heizkreises an, sobald an einem
  Thermostat eine höhere Temperatur eingestellt ist als die des Heizkreises.
- **Energiesparfunktion** passt sie an, sobald alle Thermostate niedriger
  stehen als der Heizkreis.

Laut App wirken beide nur, wenn am Heizsystem das Zeitprogramm 1 ausgewählt
und aktiv ist.

## Was Home Assistant zeigt

Bosch Smart Home hat am Gateway keinen eigenen Wert, etwa eine
„Wärmeanforderung“. Es ändert den **vorübergehenden Raum-Sollwert** von
Heizkreis 1 (`/heatingCircuits/hc1/temporaryRoomSetpoint`). In Home Assistant
ist das der Sensor **Heizkreis 1 – Vorübergehender Raum-Sollwert**, standardmäßig
aktiviert.

| Wert | Bedeutung |
| --- | --- |
| -1 | Kein vorübergehender Sollwert: das Zeitprogramm regelt die Temperatur |
| Über der Heiztemperatur des Kreises, zum Beispiel 21 oder 21,5 °C | Die Komfortwärme fordert mehr Wärme an |
| Darunter, zum Beispiel 17 °C | Die Energiesparfunktion senkt die Temperatur ab |

Die Werte hängen davon ab, wie die Thermostate eingestellt sind; 21 und 17 °C
sind nur Beispiele. Das Thermostat des Heizkreises in Home Assistant zeigt
einen aktiven vorübergehenden Sollwert als Sollwert an, und sein Attribut
`temporary_override` ist dann `true` (siehe [vorübergehender Sollwert im
Automatikbetrieb](heating-controls.md#vorübergehender-sollwert-im-automatikbetrieb)).

## Wie der Kessel reagiert

Beobachtet an einem Kessel mit KM200: Etwa ein bis zwei Minuten nach einer
Anforderung steigt die **Heizkreis 1 – Vorlauf-Solltemperatur**, und der
Brenner startet (**Wärmeerzeuger aktiv**). Etwa eine Minute nach dem Ende der
Anforderung geht der Brenner aus. Home Assistant zeigt jede Änderung mit der
nächsten Abfrage dieser Werte, nicht im selben Moment.

Ein Brennerstart ohne Anforderung von Bosch Smart Home ist oft eine
Warmwasserladung: Die Vorlauf-Solltemperatur des Wärmeerzeugers
(**Vorlauf-Solltemperatur Wärmeerzeuger**, wo die Anlage sie meldet) springt
dann zum Beispiel auf 85 °C. Auch der Beginn einer Heizzeit im Zeitprogramm
startet den Brenner.

## Das Zeitprogramm laufen lassen

Komfortwärme und Energiesparfunktion wirken nur, solange der Heizkreis seinem
Zeitprogramm folgt. Lass in Home Assistant die Betriebsart von Heizkreis 1 auf
Automatik und stelle sie nicht auf manuell, und schalte das **Aktive
Zeitprogramm** nicht von dem Programm weg, das die App erwartet. Im manuellen
Betrieb wirken Komfortwärme und Energiesparfunktion nicht.

Bosch Smart Home und Home Assistant nutzen denselben Wert. Ein Sollwert, den du
im Automatikbetrieb am Thermostat in Home Assistant einstellst, oder die Taste
**Vorübergehenden Sollwert aufheben** ersetzt, was Bosch Smart Home gesetzt hat,
bis Bosch Smart Home einen neuen Wert sendet.

## Beispiel: „Smart Home fordert Wärme an“

Dieser Template-Binärsensor ist an, solange Bosch Smart Home mehr Wärme
anfordert, als die Heiztemperatur des Kreises (die Komfortstufe seines
Zeitprogramms) vorgibt. Er ist nicht verfügbar, solange einer der beiden Werte
fehlt, damit ein Neustart oder eine Cloud-Pause keinen falschen Zustand zeigt.

Die Entity-IDs sind Beispiele; auf deinem System beginnen sie mit dem Namen
deines Geräts. Schau sie in den Einstellungen der jeweiligen Entität nach
(**Heizkreis 1 – Vorübergehender Raum-Sollwert** und die Zahl **Heizkreis 1 –
Heiztemperatur**) und ersetze sie.

```yaml
template:
  - binary_sensor:
      - name: "Smart Home fordert Wärme an"
        unique_id: smart_home_fordert_waerme_an
        # Beispiel-Entity-IDs: durch die deines Systems ersetzen.
        availability: >-
          {{ has_value('sensor.kessel_heizkreis_1_vorubergehender_raum_sollwert')
             and has_value('number.kessel_heizkreis_1_heiztemperatur') }}
        state: >-
          {% set angefordert = states('sensor.kessel_heizkreis_1_vorubergehender_raum_sollwert') | float(-1) %}
          {% set komfort = states('number.kessel_heizkreis_1_heiztemperatur') | float(0) %}
          {{ angefordert >= 0 and angefordert > komfort }}
```

-1 (kein vorübergehender Sollwert) liegt unter 0 und lässt den Sensor aus. Hat
dein Heizkreis keine Heiztemperatur, vergleiche mit einem festen Wert über dem,
den die Energiesparfunktion setzt, zum Beispiel `angefordert > 17`, und lass
die zweite Entität bei `availability` weg.

Die Energiesparfunktion lässt sich genauso anzeigen, mit
`angefordert >= 0 and angefordert < komfort` als Zustand.

## Mehr dazu

- [Vorübergehender Sollwert im Automatikbetrieb](heating-controls.md#vorübergehender-sollwert-im-automatikbetrieb)
- [Zeitprogramme Heizung und Warmwasser](heating-controls.md#zeitprogramme-heizung-und-warmwasser)
- [Buderus KM200 und andere iCom-Gateways](systems/km200-icom.de.md)
- [Heizkreise im Entitätenkatalog](entities.de.md#heizkreise)
