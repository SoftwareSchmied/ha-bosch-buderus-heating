<!-- site:en -->

# Air conditioners on a PointT gateway

Expected, untested on a real installation. I added this support in
0.9.2-beta.2 and checked it only with simulated data in automated tests. I am happy about feedback from anyone who
has such an air conditioner in the Bosch or Buderus app.

Some air conditioners appear in the account's PointT gateway list as their
own gateway with the device type `rac`. This is a **different backend** from
the [air conditioners of the second cloud](bacon-air-conditioners.md) (Midea
Climate Series): the unit is read and written through normal PointT resources
below `/airConditioning`. The same physical unit is listed either here or
there, never in both; each keeps its own stable IDs per gateway.

## Detection

Once per start, the integration reads `/system/bus` and
`/system/appliance/model`:

| `/system/bus` | `/system/appliance/model` | Result |
| --- | --- | --- |
| `Midea` | `rac-midea-gatewayconnector` | Midea unit with gateway connector |
| `Midea` | anything else, also empty | Midea unit |
| `Echonet` | any | Sharp unit |
| `No_Bus`, empty or unknown | any | no air conditioner, nothing is built |

The gateway's reported device type decides alone; a product name is never
matched. A gateway that answers nothing is detected again in the next cycle.
An air conditioner has no heating discovery, no local access and no
inventory view while the cloud is unavailable.

Up to 0.9.1 such a unit was set up like a heating system, with fault and
notification entities and a few disabled readings. They are no longer
provided and are removed at the first start of this version; one you named,
placed in an area, labelled, hid or switched off stays (as no longer
provided) until you remove it.

## Notifications

Since 0.9.3-beta.7 the unit's notification list (`/notifications`) is read in
the same bulk request as the readings; there is no request of its own. Once
the list has answered, two entities appear on the unit's device: **System
fault** (a problem sensor, on for a fault or a critical fault) and **System
notifications** (an event entity with `appeared` and `resolved`). A unit that
answers the list with 403 or 404 gets neither, and no repair notice. The
classes are read as for these units: 1–12 a fault, 13–16 a warning, 17 and 18
a maintenance message, 19 and above a fault. A refrigerant leak (display code
EHC1 or EHC2) is always a **critical** fault with the summary "Refrigerant
leak reported by the air conditioner: contact a qualified installer". Faults
end after two complete reads without them, as on a heating system (see
[faults](faults.md)). Faults and critical faults also show in the bell
notification of Home Assistant, which follows the unit's list like that of a
heating system, also after a restart; its title and texts name the air
conditioner. During an outage it keeps the faults and says that their current
status is not confirmed, until the list answers again. Expected, untested on a
real installation.

## Readings

One bulk request every 60 seconds (120 seconds with the cloud-friendly
profile) reads a fixed list: power, mode, target and room temperature, fan,
louvres, spot air direction, the five extra functions, both timers, the
schedule settings and the program configuration, the two function lists,
the solar operation state and the notification list, and from the second
cycle on every program the
unit offers as active program (at most nine, in the same request). A
path the unit does not answer leaves its function out. When the unit answers
no path at all (offline), every entity becomes unavailable. A request that fails
without an answer (no connection, timeout, server error, request limit) is held
over a short blip like every other cloud family: the entities keep their last
readings while at most three cycles in a row failed and the outage began less
than five minutes ago; a change is refused during that time and nothing is sent. A
refusal of the cloud (403, 404), a rejected sign-in, a stopped source and an
unexpected error are never held. See
[a short cloud blip](reading-validity.md#a-short-cloud-blip). Expected,
untested on a real installation.

## Entities

| Entity | Path | Default |
| --- | --- | --- |
| Climate (named after the device) | `acControl`, `operationMode`, `temperatureSetpoint`, `roomTemperature`, `fanSpeed`, `airFlowVertical`, `airFlowHorizontal`, `ecoMode` | enabled |
| Switches Full power, Sleep mode, Frost-protection heating (8 °C for Midea, 10 °C for Sharp), Air purification | `fullPowerMode`, `sleepMode`, `setbackMode`, `airPurificationMode` | enabled (since 0.9.3-beta.8) |
| Select Spot air direction | `quickAirFlows` | enabled (since 0.9.3-beta.8) |
| Numbers Switch-on timer and Switch-off timer (minutes, 0 stops the timer) | `timers/on`, `timers/off` | enabled (since 0.9.3-beta.8) |
| Switch Schedule enabled, select Active schedule, button End temporary override | `switchPrograms/enabled`, `switchPrograms/activeProgram`, `switchPrograms/temporarySetting/enabled` | enabled (since 0.9.3-beta.8) |
| Sensors Schedule 1 to 9 (the mode a program sets now, switch points as attributes) | `switchPrograms/program1` ... `program9` | enabled when the program is writable, else disabled |
| Binary sensor Solar operation (diagnostic, read only) | `/pv/enable` | disabled |
| Switch Solar operation (only where the unit reports `/pv/enable` as writable with `on` and `off`; expected, untested) | `/pv/enable` | disabled (it locks the modes auto and heat) |

- **Climate:** modes `heat_cool` (auto), `cool`, `heat`, `dry` and `fan_only`
  come only from the unit's `allowedValues`; `internalCleaning` is never
  offered. `off` switches the unit off through `acControl`; the stored mode
  stays. Fan modes `auto`, `quiet`, `low`, `medium` (`mid`), `high` and
  `turbo`, vertical and horizontal louvres with the unit's own positions (on
  an on/off unit the standard `on`/`off`), and the preset `eco`. The target
  temperature uses the reported limits and step (1 °C without a step) and is
  offered only in Celsius, while the value lies within the limits; a value
  set in °F goes to the nearest step. A mode change needs a switched-on
  unit; a unit without an on/off setting has only its modes. There is no
  `hvac_action`: a mode does not show whether the compressor runs.
- **Extra controls** exist only when the unit reports their path as writable
  and, for the functions, lists them in `standardFunctions` or
  `advancedFunctions`. Ionizer and similar functions that cannot be switched
  over PointT are never created.
- **Timers:** only in steps of 30 minutes from the reported minimum, or 0 to
  stop. A timer can switch the unit on or off later without anyone present.
- **Frost-protection heating** keeps heating while the unit is otherwise off.
- **Schedules:** switching the schedule on or off, choosing the active
  program and ending a temporary change. The switch points of the active
  program (day, time, mode, setpoint, fan) are shown in the attribute
  `switch_points` of the Active schedule select (kept out of the recorder);
  a malformed program shows none. Program names are not stored on the unit,
  so none are shown.
- **Schedule sensors:** one per program the unit offers, showing the mode
  the program sets now (`off` before the first switch point of a day),
  with the switch points, the scheduled temperature and fan
  speed, whether it is the active program and whether it can be changed.
  A program with a point in an unknown form gets no sensor.

## Changing switch points

The switch points of a program can be changed in **Configure > Schedules**
(the same dialog as for the heating programs) and with the action
`set_switch_points` on a schedule sensor. A switch point holds a mode and,
depending on the mode, a temperature and a fan speed; in the action its
level is written as `<mode> [<temperature>] [<fan speed>]`, for example
`cool 24.0 auto`, `fanOnly low` or `off`. Each setting applies until the
next switch point of the same day; before the first switch point of a day
the unit is off. When the previous day ends with the unit on, the written
week holds an explicit `off` at 00:00 for that day.

- A program is offered for changes only when the unit reports it as
  writable and the program configuration (`switchPrograms/configuration`)
  is readable; the configuration only describes, its own write flag does
  not matter. The modes, their temperature range (in °C
  when no unit is given) and the fan
  speeds come from that configuration; the number of switch points in all
  and per day and the time raster from the program, else from the
  configuration. Without them the program is shown, never changed.
- A temperature is needed exactly where a mode reports a range, within it
  and on its step (the configured step, else whole degrees),
  and only in Celsius between 10 and
  40 °C. A fan speed only from the mode's list. `off` carries neither.
  `internalCleaning` is never offered. A week without any switch point is
  not sent; switch the schedule off instead.
- The change reads the program and its configuration fresh, compares the
  program once more right before sending, sends the whole week once as
  `{"switchPoints": [...]}` and reads it back after 1, 2, 4 and 8 seconds.
  Nothing is sent again; a lost answer is resolved by reading. A program
  changed in the meantime (for example in the app) is refused.
- Expected, untested on a real installation: the form of a program; its
  type is not checked, and a program in another form is shown with a note
  in the diagnostics or not at all.

## Changes

Each action writes exactly one path: a fresh reading of that path (and of
power and solar state for a mode change), exactly one PUT, a read-back after
1, 2, 4 and 8 seconds, never a second PUT. Values outside the reported limits,
off the step or not in `allowedValues` are refused before anything is sent.
A setting the unit reports with `used=false` is refused; `available=false`
removes the control.

- **Mode change while switched off:** refused with "switch it on first". The
  mode is never sent together with a power change.
- **Mode with a temperature in one call:** refused; change them separately.
- **Solar operation:** while `/pv/enable` reads `on`, the modes auto and heat
  are refused. Without a readable solar state nothing is
  blocked. Where the unit reports `/pv/enable` as writable with the values
  `on` and `off`, the disabled switch **Solar operation** turns it on and
  off (one PUT, read back like every other change; expected, untested on a
  real unit). After switching it off, auto and heat can be chosen again: a
  mode change always reads the solar state fresh. The solar commissioning
  details are never written. On a heating gateway with a PV module the same
  path stays a reading.
- A change that was sent but not confirmed in time shows its own message; it
  may still take effect and is not sent again.

## Diagnostics

`pointt_air_conditioners` lists for each unit the detected family, the
detection state, freshness, readable and missing paths, writable paths,
offered controls, the number of listed functions, whether the active program
was read and the count of sent and refused changes. `programs_read` counts
the programs with a current reading, `program_edit_issues` lists why they
cannot be changed (for example `program_configuration_missing`,
`program_limits_missing`,
`program_modes_unknown`, `point_out_of_range`, `not_writable`) or
`editable`, and `program_writes` counts the program changes (`sent`,
`confirmed`, `refused`, `failed`). No values, program IDs or names, serial
numbers or identifiers are included.

<!-- site:de -->

## Deutsch

Erwartet, ungetestet an einer echten Anlage. Ich habe die Unterstützung in
0.9.2-beta.2 ergänzt und nur mit simulierten Daten in automatisierten Tests
geprüft. Über Rückmeldungen von
Besitzern solcher Klimageräte freue ich mich.

Klimageräte, die in der PointT-Gateway-Liste mit dem Gerätetyp `rac`
erscheinen, sind ein **eigenes Backend**, getrennt von den
[Klimageräten der Zweit-Cloud](bacon-air-conditioners.md). Die Erkennung
liest einmal je Start `/system/bus` und `/system/appliance/model` (Midea,
Midea mit Gateway-Connector, Sharp über Echonet; alles andere ist kein
Klimagerät). Ein Bündelabruf je Minute liest eine feste Pfadliste.
Scheitert ein Abruf ohne Antwort (keine Verbindung, Zeitüberschreitung,
Serverfehler, Anfragelimit), zeigen die Entitäten wie bei jeder Cloud-Familie
ihre letzten Werte, solange höchstens drei Zyklen in Folge scheiterten und der
Ausfall weniger als fünf Minuten zurückliegt; eine Änderung wird in dieser Zeit
abgelehnt und nichts gesendet. Eine Ablehnung der Cloud (403, 404), eine
abgelehnte Anmeldung, eine gestoppte Quelle und ein unerwarteter Fehler werden
nie gehalten, siehe
[kurze Cloud-Störung](reading-validity.md#a-short-cloud-blip). Erwartet,
ungetestet an einer echten Anlage.

Die Climate-Entität (aktiv, Name des Geräts) schaltet ein und aus,
wählt Betriebsart, Solltemperatur, Lüfterstufe, Lamellen und das Preset
`eco`, alles nur aus den gemeldeten Werten. Zusätzlich gibt es, seit
0.9.3-beta.8 standardmäßig aktiviert, Schalter für Volllast, Schlafmodus, Frostschutz-Heizen (8 bzw.
10 °C) und Luftreinigung, die Auswahl Spot-Luftführung, Einschalt- und
Ausschalt-Timer (30-Minuten-Schritte, 0 stoppt), Zeitprogramm aktiv, aktives
Zeitprogramm und die Taste "Temporäre Abweichung beenden", sowie den
standardmäßig deaktivierten, lesenden Sensor Solarbetrieb. Die Schaltpunkte des aktiven Programms stehen nur lesend
im Attribut `switch_points` der Auswahl "Aktives Zeitprogramm". Je Programm
gibt es einen Sensor "Zeitprogramm 1" bis "9" mit der Betriebsart, die das
Programm gerade setzt; er ist aktiv, wenn das Programm schreibbar ist, sonst
deaktiviert. Ein Wert in °F wird auf den nächsten Schritt gelegt. Ein Gerät
ohne Ein/Aus-Einstellung wechselt nur die Betriebsart.

Schaltpunkte lassen sich unter **Konfigurieren > Zeitprogramme** und mit der
Aktion `set_switch_points` ändern. Ein Schaltpunkt hat eine Betriebsart und,
je nach Betriebsart, Temperatur und Lüfterstufe; in der Aktion als
`cool 24.0 auto`, `fanOnly low` oder `off`. Er gilt bis zum nächsten
Schaltpunkt desselben Tages, vor dem ersten Schaltpunkt eines Tages ist das
Gerät aus; endet der Vortag mit eingeschaltetem Gerät, enthält die
geschriebene Woche dafür ein ausdrückliches `off` um 00:00.
Bearbeitbar ist ein Programm nur, wenn das Programm als schreibbar
gemeldet ist und die lesbare Konfiguration die Betriebsarten mit Bereichen
(ohne Einheit in °C) und Lüfterstufen sowie die Grenzen nennt; ohne
gemeldeten Schritt gelten ganze Grad. Die
Änderung liest Programm und Konfiguration frisch, vergleicht das Programm
direkt vor dem Senden noch einmal, sendet die ganze Woche genau einmal und
liest sie zurück; nichts wird wiederholt.

Jede Aktion schreibt genau einen Pfad: frisch lesen, genau ein PUT,
Rücklesen nach 1, 2, 4 und 8 Sekunden, kein zweiter Versand. Ein
Moduswechsel bei ausgeschaltetem Gerät wird abgelehnt ("zuerst einschalten").
Im Solarbetrieb sind Automatik und Heizen gesperrt. Meldet das Gerät
`/pv/enable` als beschreibbar mit `on` und `off`, schaltet der
standardmäßig deaktivierte Schalter **Solarbetrieb** ihn ein und aus (erwartet,
an keiner echten Anlage getestet); danach sind Automatik und Heizen wieder
wählbar, weil ein Moduswechsel den Solarbetrieb immer frisch liest. An einem
Heizungs-Gateway mit PV-Modul bleibt derselbe Pfad ein Messwert.

Seit 0.9.3-beta.7 wird die Meldungsliste des Geräts (`/notifications`) im
selben Bündelabruf wie die Messwerte gelesen, ohne eigene Anfrage. Sobald die
Liste geantwortet hat, erscheinen am Gerät zwei Entitäten: **Anlagenstörung**
(ein Problemsensor, an bei einer Störung oder kritischen Störung) und
**Anlagenmeldungen** (eine Ereignis-Entität mit `appeared` und `resolved`).
Ein Gerät, das die Liste mit 403 oder 404 beantwortet, bekommt keine von
beiden und keinen Reparaturhinweis. Die Klassen gelten für diese Geräte so:
1–12 Störung, 13–16 Warnung, 17 und 18 Wartungsmeldung, ab 19 Störung. Ein
Kältemittelleck (Anzeigecode EHC1 oder EHC2) ist immer eine **kritische**
Störung mit der Zusammenfassung, dass das Klimagerät ein Kältemittelleck
meldet und eine Fachkraft verständigt werden soll. Störungen enden nach zwei
vollständigen Lesungen ohne sie, wie bei einer Heizungsanlage (siehe
[Störungen](faults.md)). Störungen und kritische Störungen erscheinen auch in
der Glocken-Benachrichtigung von Home Assistant; sie folgt der Liste des
Geräts wie bei einer Heizungsanlage, auch nach einem Neustart; Titel und Texte
nennen das Klimagerät. Bei einem Ausfall behält sie die Störungen und weist
darauf hin, dass ihr aktueller Status nicht bestätigt ist, bis die Liste wieder
antwortet. Erwartet, an keiner echten Anlage getestet.
