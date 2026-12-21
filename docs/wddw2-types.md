# P01: WDDW2-Typen

## Deutsch

Ich habe die Befunde B01 und B02 im Code korrigiert.
Die Änderung ist zusammen mit den Geräteerweiterungen aus PR #76, #77
und #78 in v0.8.2-beta.5 enthalten.

### Sicherheitstemperatur

`/dhwCircuits/dhw1/safetyTemperature` liefert einen Textwert. Sein Code `on`
oder `off` meldet, ob die Sicherheitstemperatur aktiv ist. Der eigentliche
Temperaturwert wird
an anderer Stelle ermittelt. Der Ressourcenname allein rechtfertigt daher
keine Temperaturanzeige.

Ich zeige die bekannten Zustände `on` und `off` als Binärsensor
„Sicherheitstemperatur aktiv“. Unbekannte Zustände bleiben unbekannt.
Wertelisten, Referenzen, Objekte, andere Ressourcentypen und physikalische
Einheiten werden für diesen Vertrag abgewiesen. Es entsteht kein
Schreibzugriff. Ein bereits entdeckter Pfad bleibt nach fehlerhaften Antworten
in der regulären Abfragegruppe und kann sich ohne Neustart erholen.

### Startzähler

Der WDDW2-Startzähler liefert einen einfachen Zahlenwert. Am
Wärmeerzeugerpfad wird dagegen `emonValue` mit Teilwerten verwendet. Ich
unterstütze beide Formen getrennt.

| Datenquelle | Beispiel für die eindeutige Identität |
|---|---|
| Allgemeiner Skalar | `gateway:heatSources:numberOfStarts` |
| Skalar eines Wärmeerzeugers | `gateway:heatSources:hs1:numberOfStarts` |
| Strukturiertes Gesamtfeld | `gateway:heatSources:hs1:numberOfStarts:total` |
| Strukturierter Heizungsanteil | `gateway:heatSources:hs1:numberOfStarts:ch` |

Die Identitäten verwenden ausschließlich tatsächlich gelesene oder bereits
registrierte Pfade. Gleiche Zahlen werden nicht als gleichbedeutende Quellen
behandelt. Der Skalar erbt keine Statistik eines Teilzählers. Registrierung,
eigene Namen und Deaktivierungen bleiben bei einem Formatwechsel erhalten.
Nach einem Neustart werden die registrierten Formen unabhängig wiederhergestellt;
ein Platzhalter enthält keinen Messwert.

Die bestehende Prüfung endlicher, nicht negativer, ganzzahliger Werte gilt
auch für den neuen Skalar. Fehlerkennwerte, falsche Einheiten und gemischte
skalare/strukturierte Antworten ergeben keinen gültigen Zählerstand.
Die [Zählerdokumentation](start-counters.de.md) beschreibt die gemeinsamen Regeln.

### Prüfungen und Grenzen

Die [Fixtures](../tests/fixtures/wddw2/synthetic-readings.json) sind ausdrücklich
synthetisch. Die Beispielwerte und Antwortdaten stammen nicht aus einer realen
Anlage.
Die [Regressionstests](../tests/test_wddw2_types.py) prüfen Zustände,
fehlerhafte Antworten, getrennte Identitäten und Wiederherstellung.
Die erweiterten [Zählertests](../tests/test_start_counters.py) verwenden außerdem
Home-Assistant-Einrichtung, erneutes Laden und eine Recorder-Datenbank.

Diagnose-Schema 17 ergänzt die gemeinsame Prüfung des Sicherheitszustands.
Es enthält feste Ablehnungsgründe und Angaben zur Gültigkeit, aber weder
den aktuellen Zustand noch unbekannte Zustandstexte. Die Startzählerdiagnose
unterscheidet weiterhin Skalar und Teilwerte ohne deren Messwerte.

Ich habe keine realen Geräte-Schreibtests durchgeführt. Die Bestätigung der
neuen Anzeigen auf einer WDDW2-Anlage steht aus. Discovery-Grenzen, reguläre
Abfrageintervalle und vorhandene Schreibregeln bleiben erhalten.

### Bedienung (0.9.3-beta.7, erwartet, an keinem echten Gerät getestet)

Meldet die Cloud für das Gateway den Gerätetyp `wddw2`, gibt es zusätzlich
diese Steuerungen, jeweils nur, wenn das Gerät den Pfad als beschreibbar mit
passenden Werten oder Grenzen meldet. Seit 0.9.3-beta.8 sind Betriebsart,
Hand-Sollwert, Boost und Zirkulation standardmäßig aktiviert; Gerät ein/aus,
Verbrühschutz und Einheitensystem bleiben standardmäßig deaktiviert. Jede
Änderung liest die Einstellung frisch, sendet genau eine Anfrage und liest sie
zurück; nichts wird wiederholt.

- **Betriebsart Warmwasserbereiter** (`operationMode`): nur `eco`, `manual`,
  `smart` und `scheduling` sowie seit 0.9.4 die Nutzungen eines
  Tronic-Bedienteils (siehe unten), soweit das Gerät sie auflistet. Der
  Warmwasserbereiter zeigt diese Betriebsarten mit eigenen Namen; `eco`
  ist hier nicht das „Eco+“ der übrigen Gateways.
- **Manuelle Temperatur** (`manualsetpoint`, auch `manualSetpoint`) mit den
  Grenzen und dem Schritt des Geräts (ohne Schritt ganze Grad). Im manuellen
  Modus stellt auch der Warmwasserbereiter diese Temperatur ein, seit
  0.9.3-beta.7 auch in diesem Schritt; ein dort in °F gesetztes Ziel geht auf
  den nächsten Schritt ab dem Minimum.
- **Boost** (`charge`): eine Auswahl über genau die Werte, die das Gerät
  auflistet (mindestens zwei, der aktuelle darunter). Listet es genau `start`
  und `stop`, bleibt der übliche Schalter Extra-Warmwasser.
- **Warmwasserbereiter ein** (`/system/appliance/enabled`, Konfiguration):
  schaltet das ganze Gerät aus und ein; ausgeschaltet gibt es kein warmes
  Wasser.
- **Zirkulation** (`recirculation/enabled`): das Gerät braucht eine Weile
  dafür, daher wird nach 2, 4 und 8 Sekunden zurückgelesen. Listet das Gerät
  nicht genau `on` und `off` (oder gar keine Werte), gibt es statt des
  Schalters die Taste **Zirkulation starten** (aktiviert): Sie sendet bei
  jedem Druck einmal `on` und liest ebenso zurück; wo eine gemeldete Liste
  `on` nicht enthält, gibt es keine Taste.
- **Sicherheitstemperatur** (`safetyTemperature`, Konfiguration): Achtung,
  ausgeschaltet entfällt dieser Verbrühungsschutz. Der Binärsensor bleibt.
- **Einheitensystem** (`/system/systemOfUnits`, Konfiguration): nur die Werte,
  die das Gerät auflistet. **Warnhinweis:** Danach meldet das Gerät seine Werte
  in der anderen Einheit. Temperaturen rechnet Home Assistant in die Einheit
  der Statistik um, die Verbrauchswerte aus den Aufzeichnungen rechne ich
  immer in feste Einheiten um (Liter, kWh bzw. m³); keine Statistik ändert
  dadurch ihre Einheit, und es entsteht keine neue Reihe. Anders als die App
  löscht Home Assistant die Verläufe dabei nicht.

Ein Gerät, das seine Betriebsart nur meldet (nicht beschreibbar, zum Beispiel
`manual` oder `bath` bei einem Tronic-Bedienteil TR4001), zeigt sie im
Warmwasserbereiter an, bietet aber keine Änderung. Eine Betriebsart, die ich
nicht kenne, bleibt sichtbar (der Warmwasserbereiter bleibt verfügbar), wird
aber nie angeboten.

**Nutzungen eines Tronic-Bedienteils (seit 0.9.4, erwartet, an keinem
echten Gerät getestet):** Ein WDDW2 mit Tronic-Bedienteil (Modellcode
`ewi-dna-mpp`) listet in seiner Betriebsart neben `manual` die Nutzungen
`handWash` (Händewaschen), `shower` (Duschen), `bath` (Bad) und `dishWash`
(Geschirrspülen, nur bei ausgeschalteter Sicherheitstemperatur). Jede
Nutzung, die das Gerät beschreibbar auflistet, ist im Warmwasserbereiter und
in der Auswahl „Betriebsart Warmwasserbereiter“ wählbar und wird wie jede
Änderung einmal gesendet und zurückgelesen. Das Gerät hat nur einen
Sollwert: Eine Nutzung stellt ihn auf ihre feste Temperatur, und das Gerät
meldet `manual`, sobald der Sollwert zu keiner Nutzung passt; ein
geschriebenes `manual` ignoriert es. Wird bei einem solchen Gerät „Manuell“
gewählt, während es eine Nutzung meldet, sende ich deshalb statt der
Betriebsart einmal die zuletzt gesehene manuelle Temperatur an den
Hand-Sollwert und lese sie zurück (auch im Steuerungsdialog; steht dort
zugleich eine neue manuelle Temperatur, geht nur diese hinaus). Die
Temperatur merkt sich der Warmwasserbereiter auch über einen Neustart. Ist
noch keine bekannt, wird nichts gesendet, und die Meldung verweist auf die
manuelle Temperatur, deren Einstellung das Gerät ebenfalls in den manuellen
Modus bringt; liegt sie außerhalb der aktuellen Grenzen (etwa nach dem
Einschalten der Sicherheitstemperatur), wird ebenfalls nichts gesendet und
die übliche Meldung „nicht zulässig“ erscheint. Als Gerät mit Nutzungen gilt
eines, das `handWash`, `shower` oder `dishWash` auflistet; Geräte ohne
diese Nutzungen schreiben `manual` wie bisher.

Die festen Temperaturen der Stufen (`temperatureLevels/manual`, `bath` und
`handWash`, `shower` und `dishWash`) sind deaktivierte, rein lesende Sensoren
mit ihren bisherigen Namen („Hand Wash“, „Shower“, „Bath“, „Dish Wash“), damit
ihre Entitäts-IDs bleiben; seit 0.9.4 liest die Integration sie auch
bei einem abgelehnten Verzeichnis einzeln. Erwartet, an keinem echten Gerät
getestet.

Die eigenen Sollwerte je Nutzung (`operationSetpoints`) zeige ich als
deaktivierte, rein lesende Sensoren in °C, einen je Nutzung (zum Beispiel
`bath`, `shower`, `eco`, `max`): aus einem Objekt (`{"bath": "43"}`)
oder aus einer Liste von Einträgen mit `key` und `value`; ein Wert, der
keine ganze Zahl ist, bleibt unbekannt. Geschrieben wird nichts. Programm und
Urlaub bleiben wie bisher.

Nach einem bestätigten Boost (`charge`) liest die Integration den Modus der
thermischen Desinfektion (`tdMode`) und nach einer neuen Betriebsart die
Lernwoche (`learningWeek`) etwa fünf Sekunden später einmal neu, sofern das
Gerät diese Pfade gemeldet hat. Das gilt für jeden Warmwasserkreis.

### Lokale Prüfung am 23.10.2026

Ich habe beide Ausgangsfehler zunächst mit zwei fehlschlagenden
Regressionstests reproduziert. Nach der Korrektur bestehen 388 gezielte
Testfälle. Die vollständige Suite besteht mit 1.721 Fällen und 96,70 %
kombinierter Code- und Verzweigungsabdeckung unter Python 3.14.2 und
Home Assistant 2026.10.1. Die Zahl enthält parametrisierte Testvarianten.
Ruff, Formatprüfung und striktes Mypy bestehen ebenfalls.

Die vollständige Prüfung umfasst reproduzierbaren Paketbau und Import aus
einer isolierten ZIP-Installation. Für die Linux-Prüfung habe ich die
Git-Verzeichnisse des Windows-Worktrees ausdrücklich zugeordnet.
Diese Ergebnisse beschreiben den lokalen Paketabschluss. Die gemeinsame
Beta-Prüfung ist im [Release-Bericht](release.md) dokumentiert.

## English

I corrected findings B01 and B02 together with the device extensions from
#76, #77 and #78. The combined changes are included in v0.8.2-beta.5.

The DHW safety-temperature resource reports a text value. Its `on` or `off`
code indicates whether the safety temperature is active. The actual
temperature comes from a separate calculation. I therefore expose the known `on/off` codes as the
read-only binary sensor “Safety temperature active”. Unknown states remain
unknown. References, value arrays, objects, other resource types and physical
units are rejected. Discovered paths retain regular polling after malformed
responses and can recover without a restart.

The WDDW2 per-source counter is a plain number, while the corresponding
heat-source path uses `emonValue` parts. I accept both formats with
separate identities, as shown above. A source scalar never inherits the
multipart total's statistics. Existing IDs, user names and disabled entities
are preserved. Both registered forms can be restored after a restart; only
the form matching the current response produces a value.

The same finite, non-negative, whole-number validation, error markers and
dimensionless-unit checks apply to the new scalar. Mixed scalar/structured
responses do not produce valid counts. See the
[start-counter contract](start-counters.md) for the shared rules.

The linked fixtures explicitly identify their synthetic provenance. Regression
tests cover states, invalid payloads, identities and recovery. Extended
counter tests also exercise Home Assistant setup, reload and recorder statistics.
Diagnostics schema 17 reports fixed safety-state validation reasons without
the state or unknown text. Counter diagnostics retain separate scalar/part
results without counts.

I have not performed physical-device write tests. Confirmation of these new
readings on a WDDW2 installation remains outstanding. Discovery limits,
regular polling intervals and existing write policies are preserved.

Controls (0.9.3-beta.7, expected, untested on a real device): where the cloud
reports the device type `wddw2`, these controls are added, each only where
the device reports its path as writable with matching values or limits.
Since 0.9.3-beta.8 the mode, the manual setpoint, boost and recirculation
are enabled by default; the power of the device, the safety temperature and
the system of units stay disabled by default. Every change reads the setting fresh, sends exactly
one request and reads it back; nothing is sent again.

- **Water heater mode** (`operationMode`): only `eco`, `manual`, `smart` and
  `scheduling`, and since 0.9.4 the uses of a Tronic control panel
  (see below), as far as the device lists them. The water heater shows these
  modes with their own names; `eco` there is not the "Eco+" of the other
  gateways.
- **Manual temperature** (`manualsetpoint`, also `manualSetpoint`) with the
  device's limits and step (whole degrees without a step). In the manual mode
  the water heater sets this temperature too, since 0.9.3-beta.7 in the same
  step; a target set there in °F goes to the nearest step counted from the
  minimum.
- **Boost** (`charge`): a selection over exactly the values the device lists
  (at least two, the current one among them). Where it lists exactly `start`
  and `stop`, the usual extra hot water switch stays.
- **Water heater power** (`/system/appliance/enabled`, configuration):
  switches the whole device off and on; switched off there is no hot water.
- **Recirculation** (`recirculation/enabled`): the device takes a while, so
  the read-back waits 2, 4 and 8 seconds. Where the device does not list
  exactly `on` and `off` (or lists no values at all), the button **Start
  recirculation** (enabled) takes the place of the switch: each press sends
  `on` once and reads it back the same way; where a reported list leaves
  `on` out, there is no button.
- **Safety temperature** (`safetyTemperature`, configuration): note that
  switched off this protection against scalding is gone. The binary sensor
  stays.
- **Unit system** (`/system/systemOfUnits`, configuration): only the values
  the device lists. **Warning:** afterwards the device reports its values in
  the other unit. Home Assistant converts temperatures into the unit of their
  statistics, and I always convert the consumption values of the recordings
  into fixed units (litres, kWh or m³); no statistic changes its unit and no
  new series starts. Unlike the app, Home Assistant keeps the history.

A device that only reports its mode (not writable, for example `manual` or
`bath` with a Tronic TR4001 control panel) shows it at the water heater
without offering a change. A mode I do not know stays visible (the water
heater stays available) but is never offered.

**Uses of a Tronic control panel (since 0.9.4, expected, untested on a
real device):** a WDDW2 with a Tronic control panel (model code
`ewi-dna-mpp`) lists the uses `handWash` (hand wash), `shower`, `bath` and
`dishWash` (dish wash, only with the safety temperature switched off) next to
`manual` in its mode. Every use the device lists as writable can be chosen
at the water heater and in the selection "Water heater mode", and is sent
once and read back like every change. The device has a single setpoint: a
use sets it to its fixed temperature, and the device reports `manual`
whenever the setpoint matches no use; it ignores a written `manual`. So when
"Manual" is chosen on such a device while it reports a use, I send the last
manual temperature seen to its manual setpoint once instead of the mode and
read it back (also in the controls dialog; with a new manual temperature in
the same change, only that one is sent). The water heater keeps that
temperature over a restart. Without a known one nothing is sent, and the
message points to the manual temperature, whose change also puts the device
into its manual mode; with one outside the current limits (for example after
the safety temperature was switched on) nothing is sent either and the usual
"not allowed" message appears. A device with uses is one that lists
`handWash`, `shower` or `dishWash`; devices without these write `manual` as
before.

The fixed temperatures of the levels (`temperatureLevels/manual`, `bath`,
`handWash`, `shower` and `dishWash`) are disabled read-only sensors with
their names of before ("Hand Wash", "Shower", "Bath", "Dish Wash"), so their
entity IDs stay; since 0.9.4 the integration also reads them one by
one when the directory is refused. Expected, untested on a real device.

The custom setpoints per use (`operationSetpoints`) are disabled read-only
sensors in °C, one per use (for example `bath`, `shower`, `eco`, `max`):
from one object (`{"bath": "43"}`) or from a list of entries with `key` and
`value`; a value that is no whole number stays unknown. Nothing is written.
Program and holiday stay as they were.

After a confirmed boost (`charge`) the integration reads the thermal
disinfection mode (`tdMode`) again, and after a new mode the learning week
(`learningWeek`), once, about five seconds later, where the device reported
these paths. This applies to every hot water circuit.

Local validation on 23 October 2026: both initial defects were reproduced by
two failing regression tests. After the correction, 388 targeted cases and
the full suite of 1,721 cases pass, with 96.70% combined line and branch
coverage on Python 3.14.2 and Home Assistant 2026.10.1. Counts include
parameterized cases. Ruff, formatting and strict Mypy pass. The full suite
also checks reproducible packaging and an isolated ZIP import. Linux tests
use explicit Git directory mappings for the Windows worktree. These results
describe the local package checks. The combined beta verification is documented
in the [release report](release.md).
