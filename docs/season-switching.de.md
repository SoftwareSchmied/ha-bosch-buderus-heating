# Saisonumschaltung

Die Auswahl **Saisonumschaltung** steuert die zentrale Saisoneinstellung eines
Gateways über `/system/seasonOptimizer/mode`. Sie erscheint nur, wenn genau
diese Ressource mit Textoptionen und Schreibberechtigung erkannt wird. Sie legt
keine eigene Einstellung für jeden Heizkreis an; zu Heizkreisen, die eine eigene
Umschaltung melden, siehe [Je Heizkreis](#je-heizkreis).

| Angebotener Code | Englische Bezeichnung | Deutsche Bezeichnung |
| --- | --- | --- |
| `off` | Heating/cooling off | Heizen/Kühlen aus |
| `automatic` | Automatic | Automatisch |
| `forcedHeat` | Heating only | Nur Heizbetrieb |
| `forcedCool` | Cooling only | Nur Kühlbetrieb |

Es erscheinen nur Optionen, die das Gateway anbietet. Eine Installation, die nur
`off`, `automatic` und `forcedHeat` anbietet, bekommt keine Kühloption. Wie bei
den vorhandenen Auswahl-Bedienelementen bleiben zusätzlich gemeldete Codes unter
ihrem eigenen Text verfügbar. Nicht angebotene Optionen werden abgelehnt, und
die Optionen werden bei der normalen Abfrage mit den Metadaten der Ressource
aktualisiert.

„Nur Heizbetrieb“ schaltet die Heizsaison ein. Betriebsart, Zeitprogramm,
Solltemperatur und andere Betriebsbedingungen des Heizkreises bestimmen
weiterhin den Wärmebedarf. Die Option verlangt keinen Dauerbetrieb des
Verdichters. „Automatisch“ gibt die Saisonwahl an den Regler zurück. Diese
Auswahl schreibt keine Warmwassereinstellungen und ändert keine Heiz- oder
Kühlschwellen.

Der vorhandene Sensor **Aktueller Heiz-/Kühlstatus** liest
`/system/globalSeasonOptimizer/currentMode`. Er zeigt den tatsächlichen Status
`off`, `heating` oder `cooling` getrennt von der angeforderten
Saisoneinstellung. Vorhandene ältere Statuscodes und Identitäten der Entitäten
bleiben erhalten. Dieser Diagnosesensor bleibt standardmäßig deaktiviert;
aktiviere ihn bei Bedarf in den Einstellungen der Entität. Vorhandene
Entscheidungen zur Aktivierung von Entitäten bleiben erhalten.

Seit 0.9.3-beta.7 übernimmt der Thermostat eines Heizkreises die Saison jedes
Kreises aus dem eigenen Status des Kreises (`currentSuWiMode` mit
`heatCoolMode`), nicht aus diesem zentralen Status; siehe [Heiz- und
Kühlsaison](heating-controls.md#heating-and-cooling-season). Bei iCom-Gateways
kennt der Status des Kreises auch den Sommerzustand `idle` (angezeigt als
„Sommerbetrieb“).

Die Einstellung behält ihr normales Abfrageintervall von fünf Minuten, oder zehn
Minuten mit dem Cloud-schonenden Profil. Eine Änderung verwendet den
gemeinsamen, geprüften Schreibdienst: höchstens ein PUT, danach das Zurücklesen
derselben Einstellung. Die Auswahl aktualisiert sich erst nach dieser
Bestätigung. Der tatsächliche Betriebsstatus ändert sich mit seiner normalen
Abfrage, ohne aus der gewählten Einstellung abgeleitet zu werden. Es kommen
keine zusätzlichen Cloud-Anfragen im Hintergrund hinzu.

Eine nicht verfügbare Ressource, eine entzogene Schreibberechtigung oder eine
Pause wegen eines Ratenlimits der Cloud verhindert das Schreiben. Fehlt die
Bestätigung durch das Zurücklesen, wird ein Fehler gemeldet, statt einen Erfolg
zu behaupten. Die Diagnose zeigt, ob das Bedienelement verfügbar sein darf, die
bekannten angebotenen Optionen und die Anzahl anderer Optionen, ohne aktuelle
Einstellungen oder unbekannte Optionstexte zu exportieren.

## Je Heizkreis

Seit 0.9.2 bekommt ein Heizkreis, der seine eigene Sommer-/Winterumschaltung
meldet (`suWiSwitchMode`), die Auswahl **Sommer-/Winterumschaltung** mit den
Codes, die er anbietet, aus `automatic` (Automatisch), `forced` (Nur
Heizbetrieb), `cooling` (Nur Kühlbetrieb) und `off` (Aus), sowie die Zahl
**Heizgrenze Außentemperatur** (`suWiThreshold`). iCom- und KM200-Gateways
melden diese Pfade, ebenso einige K30- und K40-Gateways, manchmal nur für einen
Heizkreis. Andere K40-Gateways, wie meines, melden nur die zentrale Auswahl
oben. Die Kreise eines Raumreglers behalten ihre eigenen Einstellungen.
Schreibregeln, die Kühlschwelle und die Sperren sind unter
[Heizungsbedienung](heating-controls.md#heating-circuit-settings-summerwinter-cooling-and-temperature-levels)
beschrieben. Seit 0.9.4 lässt sich der Thermostat eines Kreises, dessen
Betriebsart kein „Aus“ anbietet, mit dieser Umschaltung ausschalten, aber nur an
einer Anlage ohne die zentrale Auswahl; siehe
[Heizungsbedienung](heating-controls.md#switching-a-circuit-off-with-its-summerwinter-switching).
Erwartet, an einer echten Installation nicht getestet.

## Belege und Grenzen

Lokale Aufzeichnungen vom 2026-10-11 zeigen eine schreibbare Saisoneinstellung
mit den Optionen `off`, `automatic` und `forcedHeat`. Die frühere Aufzeichnung
enthält `off` und den Heizkreisstatus `summer_idle`; das spätere Zurücklesen
enthält `forcedHeat`, den tatsächlichen Saisonstatus `heating` und den
Heizkreisstatus `heating_manual_on`. Diese Aufzeichnungen belegen die zugrunde
liegende Einstellung an dieser Installation. Sie sind kein physischer Test
dieser neuen Auswahl in Home Assistant. Kühlen und andere Installationen
brauchen ihre eigenen angebotenen Fähigkeiten und eine Prüfung im Feld. Das
Repository enthält keine rohen Exporte von Installationen.
