# Raumregler TC100.2 und CT200 in Home Assistant: was funktioniert?

**Kurz gesagt:** Raumregler der Plattform RRC 2.0 wie TC100.2 und CT200
funktionieren über die Cloud: Jede Zone bekommt ihre eigene Klimaentität, mit
Programmen, vorübergehendem Sollwert, Abwesenheiten, Boost, Abwesenheitsmodus,
Warmwasser und den Funkgeräten. Die Alltagsfunktionen sind an einem echten
TC100.2 bestätigt; der CT200 ist eingebaut und erwartet, ungetestet, und ich
freue mich über den ersten Bericht einer echten Anlage.

## Was du bekommst

| Funktion | Stand an einem TC100.2 |
| --- | --- |
| Zonenwerte, manueller Betrieb oder Zeitprogramm, manueller Sollwert | bestätigt |
| Vorübergehender Sollwert und seine Aufheben-Taste, **Nächsten Schaltpunkt vorziehen** | bestätigt |
| Programmauswahl je Zone, mit den Programmnamen | bestätigt |
| Fenster-offen-Erkennung einer Zone | bestätigt (aus und ein) |
| Abwesenheiten: eintägige Abwesenheit angelegt und gelöscht | bestätigt |
| Boost, Abwesenheitsmodus, Warmwasser-Betriebsart | bestätigt |
| Funkgeräte mit Batterie- und Ventilzustand | sehen richtig aus |
| Schaltpunkte bearbeiten, Heizkreis-Einstellungen, Störungs- und Wartungssensoren, Energiehistorie | erwartet, ungetestet |
| CT200 (jede Funktion) | erwartet, ungetestet |

Die Integration erkennt diese Regler an ihren Ressourcen, nie an einem
Modellnamen. Jede Änderung wird gegen die Grenzen des Reglers geprüft, einmal
gesendet und zurückgelesen. Einen lokalen Zugang für Raumregler gibt es nicht.

## Was du brauchst

- Den Regler in seiner aktuellen App eingerichtet, EasyControl (Bosch) oder
  MyMode (Buderus), mit einer SingleKey ID.
- In der Einrichtung die Marke dieser App.
- Ein Regler mit älterer Firmware erscheint erst in der Geräteliste des Kontos,
  wenn seine Firmware aktualisiert und er in der aktuellen App mit der
  SingleKey ID eingerichtet wurde.

## Einrichten

1. Installiere die Integration und füge sie mit **Cloud-Zugang** hinzu.
2. Wähle die Marke der App, in der der Regler eingerichtet ist, und melde dich
   mit ihrer SingleKey ID an.
3. Wähle den Regler aus.
4. Ändere die Heizzeiten unter **Konfigurieren → Zeitprogramme Raumregler**.

## Läuft mit

Von einem Nutzer gemeldet (Einzelheiten unter [bestätigte
Installationen](../confirmed-installations.de.md)): ein Buderus Logano plus
GB212, Gas-Brennwertkessel (GB212-22 H), mit einem Logamatic TC100.2 mit fünf
Zonen, eingebautem WLAN und Firmware 05.04.00. Dort bestätigt: Werte, Störungen
und Meldungen, der Startzähler, Sollwerte, Betriebsarten, Programmauswahl,
vorübergehender Sollwert, Vorziehen des nächsten Schaltpunkts,
Fenster-offen-Erkennung und Abwesenheiten der Zonen, die
Warmwasser-Betriebsart, Boost, Abwesenheitsmodus und die Heizkörperthermostate.

## Häufige Fragen

### Funktioniert der CT200?

Der CT200 gehört zur selben Plattform und ist eingebaut, aber ein echter CT200
wurde noch nicht gemeldet. Wenn du einen hast, teile bitte unter [Share your
installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81)
mit, wie er läuft, am besten mit den [Diagnosedaten](../diagnostics.de.md#diagnosedaten-herunterladen).
Kann die Anmeldung ihn nicht lesen, zeigt die Diagnose `access_reason:
scope_or_permission_denied`.

### Was bleibt in der App?

Die Art des Heizsystems ändern, Räume anlegen, umbenennen und löschen,
Funkgeräte anlernen und entfernen sowie der EcoDesign-Export.

### Kann ich den Regler ohne Cloud nutzen?

Nein. Für diese Regler ist keine lokale Schnittstelle dokumentiert, und ihre
App verbindet sich nur über die Cloud.

## Mehr dazu

- [Raumregler: alle Funktionen](../room-controllers.md), mit dem, was bestätigt
  und was erwartet, ungetestet ist
- [RRC-Zonen und Zeitprogramme](../rrc-zones-and-schedules.md)
- [Zonenbedienung](../zone-controls.md)
- [Störungen und Meldungen](../faults.de.md)
