<!-- site:en -->

# Air conditioners on a PointT gateway

Expected, untested on a real installation. I checked this support only with
simulated data in automated tests. I am happy about feedback from anyone who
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

**Update from 0.9.1 or older:** there such a unit was set up like a heating
system, with fault and notification entities and a few disabled readings.
They are no longer provided and are removed at the first start after the
update; one you named,
placed in an area, labelled, hid or switched off stays (as no longer
provided) until you remove it.

## Notifications

The unit's notification list (`/notifications`) is read in
the same bulk request as the readings; there is no request of its own. Once
the list has answered, two entities appear on the unit's device: **System
fault** (a problem sensor, on for a fault or a critical fault) and **System
notifications** (an event entity with `appeared` and `resolved`). A unit that
answers the list with 403 or 404 gets neither, and no repair notice. The
classes are read as for these units: 1–12 a fault, 13–16 a warning, 17 and 18
a maintenance message, 19 and 20 a fault, 21 and above a general message (a
warning, see [faults](faults.md#notification-classes)). A refrigerant leak (display code
EHC1 or EHC2) is always a **critical** fault with the summary "Refrigerant
leak reported by the air conditioner: contact a qualified installer". A fault
of class 19 or 20 that is no refrigerant leak has the summary "Fault of the
Wi-Fi module of the air conditioner: press the AUX button on the indoor unit
for more than 10 seconds; if the fault remains, contact a qualified
installer". Faults
end after two complete reads without them, as on a heating system (see
[faults](faults.md)). Faults and critical faults also show in the bell
notification of Home Assistant, which follows the unit's list like that of a
heating system, also after a restart; its title and texts name the air
conditioner. During an outage it keeps the faults and says that their current
status is not confirmed, until the list answers again. Expected, untested on a
real installation.

## Readings

One bulk request every 60 seconds (120 seconds with the cloud-friendly
profile) reads the unit the way the Bosch and IVT apps read it: the two
function lists (`standardFunctions`, `advancedFunctions`), the schedule list
(`switchPrograms/list`), the solar list (`/pv/list`), the notification
list and the state and switch of the solar commissioning
(`/pv/commissioning/state`, `/pv/commissioning/enable`), and from the second cycle on program 1 and program 2 when the unit
offers them as active program (in the same request). Each list carries its
members as complete readings: power, mode, target and room temperature, fan,
louvres and spot air direction in `standardFunctions`, the extra functions
and both timers in `advancedFunctions`, the schedule settings and the
program configuration in the schedule list, the solar operation state in the
solar list. Their values, limits, steps, options and write flags are taken
from there; a function is never read on its own while its list carries it
(some units refuse that single reading with 403). A member the list names
without a value, or every member of a list the unit does not offer (403,
404), is read on its own path instead, in a second request the first time and
then together with the lists. A function the readable function list does not
name is not offered by the unit and is not read. A path the unit does not
answer leaves its function out. A list that gets no answer in one cycle
(server error, timeout) while the other paths answer keeps the last readings
of its members for up to three polling intervals after its last answer, like
every other cloud reading; a list the unit refuses (403, 404) keeps nothing.
When the unit answers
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
| Switches Full power, Sleep mode, Frost-protection heating (8 °C for Midea, 10 °C for Sharp), Air purification | `fullPowerMode`, `sleepMode`, `setbackMode`, `airPurificationMode` | enabled |
| Select Spot air direction | `quickAirFlows` | enabled |
| Numbers Switch-on timer and Switch-off timer (minutes, 0 stops the timer) | `timers/on`, `timers/off` | enabled |
| Switch Schedule enabled, select Active schedule, button End temporary override | `switchPrograms/enabled`, `switchPrograms/activeProgram`, `switchPrograms/temporarySetting/enabled` | enabled |
| Sensors Schedule 1 and 2 (the mode a program sets now, switch points as attributes) | `switchPrograms/program1`, `program2` | enabled when the program is writable, else disabled |
| Binary sensor Solar operation (diagnostic, read only) | `/pv/enable` | disabled |
| Switch Solar operation (only where the unit reports `/pv/enable` as writable with `on` and `off`; expected, untested) | `/pv/enable` | disabled (it locks the modes auto and heat) |
| Sensors Solar commissioning state and Solar commissioning enabled (diagnostic, read only, shown as reported, each once the unit answers it) | `/pv/commissioning/state`, `/pv/commissioning/enable` | disabled |

- **Climate:** modes `heat_cool` (auto), `cool`, `heat`, `dry` and `fan_only`
  come only from the unit's `allowedValues`; `internalCleaning` is never
  offered. `off` switches the unit off through `acControl`; the stored mode
  stays. Fan modes `auto`, `quiet`, `low`, `medium` (`mid`), `high` and
  `turbo`, vertical and horizontal louvres with the unit's own positions (on
  an on/off unit the standard `on`/`off`; an empty position is shown as
  none and never offered), and the preset `eco`. The room and target
  temperature are in Celsius, also when the unit reports no unit (as in the
  apps); a temperature reported in another unit is not shown. The target
  temperature uses the reported limits (10 to 40 °C only for a limit the unit
  does not report) and moves in whole degrees (a coarser reported step
  stays), and is
  offered while the unit reports it as writable and the value lies within the
  limits; a value set in °F goes to the nearest step. Choosing a mode on a
  switched-off unit sets the mode and then switches the unit on (two
  changes, the mode first); a unit without a writable on/off setting only
  gets the mode. There is no `hvac_action`: a mode does not show whether the
  compressor runs.
- **Extra controls** exist only when the unit reports their path as writable
  and, for the functions, lists them in `standardFunctions` or
  `advancedFunctions`. Ionizer and similar functions that cannot be switched
  over PointT are never created.
- **Timers:** in minutes (also when the unit reports no unit), only in steps
  of 30 minutes from the reported minimum, or 0 to stop. A timer can switch
  the unit on or off later without anyone present.
- **Frost-protection heating** keeps heating while the unit is otherwise off.
- **Schedules:** switching the schedule on or off, choosing the active
  program and ending a temporary change. The Active schedule select offers
  program 1 and program 2, the two programs the apps show, and exists only
  when the unit offers both; a program 3 to 9 the unit reports as active is
  shown there while it is active. A select an earlier version created for a
  unit that offers only one of the two is removed once, unless it was
  changed in Home Assistant. The switch points of the active
  program (day, time, mode, setpoint, fan) are shown in the attribute
  `switch_points` of the Active schedule select (kept out of the recorder);
  a malformed program shows none. Program names are not stored on the unit,
  so none are shown.
- **Schedule sensors:** one for program 1 and one for program 2 when the
  unit offers them (the apps show these two), showing the mode
  the program sets now (`off` before the first switch point of a day),
  with the switch points, the scheduled temperature and fan
  speed, whether it is the active program and whether it can be changed.
  A program with a point in an unknown form gets no sensor. Sensors of
  programs 3 to 9 that an earlier version created are removed once, unless
  they were changed in Home Assistant (name, entity ID, icon, area, labels,
  switched off or hidden); such a changed one stays as an unavailable entity
  and can be deleted under **Settings → Devices & services → Entities**.

## Changing switch points

The switch points of a program can be changed in **Configure → Heating and hot
water schedules** (the same dialog as for the heating programs) and with the
action `set_switch_points` on a schedule sensor. A switch point holds a mode
and, depending on the mode, a temperature and a fan speed; in the action its
level is written as `<mode> [<temperature>] [<fan speed>]`, for example `cool
24.0 auto`, `fanOnly low` or `off`. Each setting applies until the next switch
point of the same day; before the first switch point of a day the unit is off.
When the previous day ends with the unit on, the written week holds an explicit
`off` at 00:00 for that day.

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
  and only in Celsius. A fan speed only from the mode's list. `off` carries neither.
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

Each change writes exactly one path: a fresh reading (and of power and solar
state for a mode change), exactly one PUT on the function's own path, a
read-back after 1, 2, 4 and 8 seconds, never a second PUT. Choosing a mode on
a switched-off unit makes two changes (see below). For a function
taken from a list, the fresh reading and the read-back read that list again,
as the apps reload the list after a change; the function's own path is only
written. Values outside the reported limits,
off the step or not in `allowedValues` are refused before anything is sent.
A setting the unit reports with `used=false` is refused; `available=false`
removes the control.

- **Mode change while switched off:** sent like in the apps; the climate
  entity then switches the unit on with a second change, so it starts in the
  chosen mode. A unit that shows a mode set while off only once it runs is
  switched on all the same, and the mode is read once more; if it still
  differs, the change is reported as not confirmed. A missing on/off reading
  does not block a mode change; the unit is then not switched on.
- **Mode with a temperature in one call:** refused; change them separately.
- **Solar operation:** while `/pv/enable` reads `on`, the modes auto and heat
  are refused. Without a readable solar state nothing is
  blocked. Where the unit reports `/pv/enable` as writable with the values
  `on` and `off`, the disabled switch **Solar operation** turns it on and
  off (one PUT, read back like every other change; expected, untested on a
  real unit). After switching it off, auto and heat can be chosen again: a
  mode change always reads the solar state fresh. The solar commissioning is
  never written: its state (and its switch where the unit answers it) is
  only shown; its settings with the address and port of the inverter and the
  inverter details are never read. On a heating gateway with a PV module the same
  path stays a reading.
- A change that was sent but not confirmed in time shows its own message; it
  may still take effect and is not sent again.

## Diagnostics

`pointt_air_conditioners` lists for each unit the detected family, the
detection state, freshness, readable and missing paths, writable paths,
offered controls, the number of listed functions, whether the active program
was read and the count of sent and refused changes. `lists` tells for each
list (`standard`, `advanced`, `schedule`, `solar`) how it answered
(`read`, `refused`, `unanswered`), how many members it names and carries
with a value, their types and unknown field names, when it was last read and,
in `members`, for each member it carries its type, unit, limits, step, write
flag, number of options and whether a value came along (not the value);
`value_sources` names the paths taken from a list, those read on their
own and those `held` from a list without an answer, `own_path_reads` the paths read on their own in every cycle. `programs_read` counts
the programs with a current reading, `program_edit_issues` lists why they
cannot be changed (for example `program_configuration_missing`,
`program_limits_missing`,
`program_modes_unknown`, `point_out_of_range`, `not_writable`) or
`editable`, and `program_writes` counts the program changes (`sent`,
`confirmed`, `refused`, `failed`). No values, program IDs or names, serial
numbers or identifiers are included.

<!-- site:de -->

## Deutsch

Erwartet, an einer echten Anlage ungetestet. Ich habe diese Unterstützung nur
mit simulierten Daten in automatisierten Tests geprüft. Über Rückmeldungen von
allen, die ein solches Klimagerät in der Bosch- oder Buderus-App haben, freue
ich mich.

Manche Klimageräte erscheinen in der PointT-Gateway-Liste des Kontos als
eigenes Gateway mit dem Gerätetyp `rac`. Das ist ein **anderes Backend** als
bei den [Klimageräten der zweiten Cloud](bacon-air-conditioners.md) (Midea
Climate Series): Das Gerät wird über normale PointT-Ressourcen unterhalb von
`/airConditioning` gelesen und geschrieben. Dasselbe physische Gerät steht
entweder hier oder dort, nie in beiden; jedes behält seine eigenen stabilen IDs
je Gateway.

### Erkennung

Einmal je Start liest die Integration `/system/bus` und
`/system/appliance/model`:

| `/system/bus` | `/system/appliance/model` | Ergebnis |
| --- | --- | --- |
| `Midea` | `rac-midea-gatewayconnector` | Midea-Gerät mit Gateway-Connector |
| `Midea` | alles andere, auch leer | Midea-Gerät |
| `Echonet` | beliebig | Sharp-Gerät |
| `No_Bus`, leer oder unbekannt | beliebig | kein Klimagerät, es wird nichts angelegt |

Allein der gemeldete Gerätetyp des Gateways entscheidet; ein Produktname wird
nie abgeglichen. Ein Gateway, das nichts beantwortet, wird im nächsten Zyklus
erneut erkannt. Ein Klimagerät hat keine Heizungs-Discovery, keinen lokalen
Zugang und keine Bestandsansicht, solange die Cloud nicht verfügbar ist.

**Update von 0.9.1 oder älter:** Dort wurde ein solches Gerät wie eine
Heizungsanlage eingerichtet, mit Störungs- und Meldungs-Entitäten und einigen
deaktivierten Messwerten. Diese werden nicht mehr bereitgestellt und beim
ersten Start nach dem Update entfernt;
eine Entität, die du umbenannt, einem Bereich zugeordnet, mit einem Label
versehen, ausgeblendet oder deaktiviert hast, bleibt (als nicht mehr
bereitgestellt), bis du sie entfernst.

### Meldungen

Die Meldungsliste des Geräts (`/notifications`) wird im
selben Bündelabruf wie die Messwerte gelesen; eine eigene Anfrage gibt es
nicht. Sobald die Liste geantwortet hat, erscheinen am Gerät zwei Entitäten:
**Anlagenstörung** (ein Problemsensor, an bei einer Störung oder kritischen
Störung) und **Anlagenmeldungen** (eine Ereignis-Entität mit `appeared` und
`resolved`). Ein Gerät, das die Liste mit 403 oder 404 beantwortet, erhält
keine von beiden und keinen Reparaturhinweis. Die Klassen werden für diese
Geräte so gelesen: 1–12 Störung, 13–16 Warnung, 17 und 18 Wartungsmeldung, 19
und 20 Störung, ab 21 allgemeine Meldung (eine Warnung, siehe
[Störungen](faults.de.md#meldungsklassen)). Ein Kältemittelleck (Anzeigecode EHC1 oder EHC2) ist immer eine
**kritische** Störung mit der Zusammenfassung, dass das Klimagerät ein
Kältemittelleck meldet und eine qualifizierte Fachkraft verständigt werden
soll. Eine Störung der Klasse 19 oder 20, die kein Kältemittelleck ist, hat
die Zusammenfassung „Störung am WLAN-Modul des Klimageräts: die AUX-Taste am
Innengerät länger als 10 Sekunden drücken; bleibt die Störung, den
Fachbetrieb verständigen“. Störungen enden nach zwei vollständigen Lesungen ohne sie, wie bei einer
Heizungsanlage (siehe [Störungen](faults.md)). Störungen und kritische
Störungen erscheinen auch in der Glocken-Benachrichtigung von Home Assistant;
sie folgt der Liste des Geräts wie bei einer Heizungsanlage, auch nach einem
Neustart; Titel und Texte nennen das Klimagerät. Bei einem Ausfall behält sie
die Störungen und weist darauf hin, dass ihr aktueller Status nicht bestätigt
ist, bis die Liste wieder antwortet. Erwartet, an einer echten Anlage
ungetestet.

### Messwerte

Ein Bündelabruf alle 60 Sekunden (120 Sekunden mit dem cloudschonenden Profil)
liest das Gerät so, wie die Bosch- und IVT-Apps es lesen: die beiden
Funktionslisten (`standardFunctions`, `advancedFunctions`), die Liste der
Zeitprogramme (`switchPrograms/list`), die Solarliste (`/pv/list`), die
Meldungsliste sowie Status und Schalter der PV-Inbetriebnahme
(`/pv/commissioning/state`, `/pv/commissioning/enable`), und ab dem zweiten Zyklus Programm 1 und Programm 2, wenn das
Gerät sie als aktives Programm anbietet (im selben Abruf). Jede Liste enthält
ihre Einträge als vollständige Messwerte: Ein/Aus, Betriebsart, Soll- und
Raumtemperatur, Lüfter, Lamellen und Spot-Luftführung in
`standardFunctions`, die Zusatzfunktionen und beide Timer in
`advancedFunctions`, die Einstellungen der Zeitprogramme und die
Programmkonfiguration in der Programmliste, den Zustand des Solarbetriebs in
der Solarliste. Werte, Grenzen, Schrittweiten, Auswahlwerte und
Schreibkennungen kommen von dort; eine Funktion wird nie einzeln gelesen,
solange ihre Liste sie enthält (manche Geräte lehnen dieses Einzellesen mit
403 ab). Ein Eintrag, den die Liste ohne Wert nennt, oder alle Einträge einer
Liste, die das Gerät nicht anbietet (403, 404), werden stattdessen über ihren
eigenen Pfad gelesen, beim ersten Mal in einem zweiten Abruf, danach zusammen
mit den Listen. Eine Funktion, die die lesbare Funktionsliste nicht nennt,
bietet das Gerät nicht an; sie wird nicht gelesen. Ein Pfad, den das Gerät
nicht beantwortet, lässt seine Funktion weg. Eine Liste, die in einem Zyklus
keine Antwort erhält (Serverfehler, Zeitüberschreitung), während die anderen
Pfade antworten, behält die letzten Werte ihrer Einträge bis zu drei
Abrufintervalle nach ihrer letzten Antwort, wie jeder andere Cloud-Messwert;
eine Liste, die das Gerät ablehnt (403, 404), behält nichts. Beantwortet das
Gerät gar keinen Pfad (offline),
werden alle Entitäten nicht verfügbar. Ein Abruf, der ohne Antwort scheitert
(keine Verbindung, Zeitüberschreitung, Serverfehler, Anfragelimit), wird wie
bei jeder anderen Cloud-Familie über eine kurze Störung hinweg gehalten: Die
Entitäten behalten ihre letzten Werte, solange höchstens drei Zyklen in Folge
gescheitert sind und der Ausfall vor weniger als fünf Minuten begann; eine
Änderung wird in dieser Zeit abgelehnt und nichts gesendet. Eine Ablehnung der
Cloud (403, 404), eine abgelehnte Anmeldung, eine gestoppte Quelle und ein
unerwarteter Fehler werden nie gehalten. Siehe [kurze
Cloud-Störung](reading-validity.de.md#ein-kurzer-cloud-aussetzer). Erwartet, an einer
echten Anlage ungetestet.

### Entitäten

| Entität | Pfad | Standard |
| --- | --- | --- |
| Klima (nach dem Gerät benannt) | `acControl`, `operationMode`, `temperatureSetpoint`, `roomTemperature`, `fanSpeed`, `airFlowVertical`, `airFlowHorizontal`, `ecoMode` | aktiviert |
| Schalter Volllast, Schlafmodus, Frostschutz-Heizen (8 °C bei Midea, 10 °C bei Sharp), Luftreinigung | `fullPowerMode`, `sleepMode`, `setbackMode`, `airPurificationMode` | aktiviert |
| Auswahl Spot-Luftführung | `quickAirFlows` | aktiviert |
| Zahlen Einschalt-Timer und Ausschalt-Timer (Minuten, 0 stoppt den Timer) | `timers/on`, `timers/off` | aktiviert |
| Schalter Zeitprogramm aktiv, Auswahl Aktives Zeitprogramm, Taste Temporäre Abweichung beenden | `switchPrograms/enabled`, `switchPrograms/activeProgram`, `switchPrograms/temporarySetting/enabled` | aktiviert |
| Sensoren Zeitprogramm 1 und 2 (die Betriebsart, die ein Programm gerade setzt, Schaltpunkte als Attribute) | `switchPrograms/program1`, `program2` | aktiviert, wenn das Programm beschreibbar ist, sonst deaktiviert |
| Binärsensor Solarbetrieb (Diagnose, nur lesend) | `/pv/enable` | deaktiviert |
| Schalter Solarbetrieb (nur wo das Gerät `/pv/enable` als beschreibbar mit `on` und `off` meldet; erwartet, ungetestet) | `/pv/enable` | deaktiviert (er sperrt die Betriebsarten Automatik und Heizen) |
| Sensoren Status PV-Inbetriebnahme und PV-Inbetriebnahme aktiviert (Diagnose, nur lesend, wie gemeldet, jeweils sobald das Gerät antwortet) | `/pv/commissioning/state`, `/pv/commissioning/enable` | deaktiviert |

- **Klima:** Die Betriebsarten `heat_cool` (Automatik), `cool`, `heat`, `dry`
  und `fan_only` kommen nur aus den `allowedValues` des Geräts;
  `internalCleaning` wird nie angeboten. `off` schaltet das Gerät über
  `acControl` aus; die gespeicherte Betriebsart bleibt. Lüfterstufen `auto`,
  `quiet`, `low`, `medium` (`mid`), `high` und `turbo`, vertikale und
  horizontale Lamellen mit den eigenen Stellungen des Geräts (bei einem Gerät
  mit nur Ein/Aus die Standardwerte `on`/`off`; eine leere Stellung wird als
  keine gezeigt und nie angeboten) und die Voreinstellung `eco`. Raum- und
  Solltemperatur sind in Celsius, auch wenn das Gerät keine Einheit meldet (so
  halten es auch die Apps); eine in einer anderen Einheit gemeldete Temperatur wird nicht
  gezeigt. Die Solltemperatur verwendet die gemeldeten Grenzen (10 bis 40 °C
  nur für eine Grenze, die das Gerät nicht meldet) und geht in ganzen Grad
  (eine gröbere gemeldete Schrittweite bleibt) und wird
  angeboten, solange das Gerät
  sie als beschreibbar meldet und der Wert innerhalb der Grenzen liegt; ein in
  °F gesetzter Wert wird auf den nächsten Schritt gelegt. Eine Betriebsart, die
  bei ausgeschaltetem Gerät gewählt wird, wird gesetzt und das Gerät danach
  eingeschaltet (zwei Änderungen, zuerst die Betriebsart); ein Gerät ohne
  beschreibbare Ein/Aus-Einstellung erhält nur die Betriebsart. Es gibt kein
  `hvac_action`: Eine Betriebsart zeigt nicht, ob der Kompressor läuft.
- **Zusätzliche Bedienelemente** gibt es nur, wenn das Gerät ihren Pfad als
  beschreibbar meldet und, bei den Funktionen, sie in `standardFunctions` oder
  `advancedFunctions` aufführt. Ionisator und ähnliche Funktionen, die sich
  über PointT nicht schalten lassen, werden nie angelegt.
- **Timer:** in Minuten (auch wenn das Gerät keine Einheit meldet), nur in
  Schritten von 30 Minuten ab dem gemeldeten Minimum, oder 0 zum Stoppen. Ein
  Timer kann das Gerät später ein- oder ausschalten, ohne dass jemand
  anwesend ist.
- **Frostschutz-Heizen** heizt weiter, während das Gerät sonst aus ist.
- **Zeitprogramme:** das Zeitprogramm ein- oder ausschalten, das aktive
  Programm wählen und eine temporäre Abweichung beenden. Die Auswahl Aktives
  Zeitprogramm bietet Programm 1 und Programm 2 an, die beiden Programme der
  Apps, und gibt es nur, wenn das Gerät beide anbietet; ein Programm 3 bis 9,
  das das Gerät als aktiv meldet, wird dort gezeigt, solange es aktiv ist.
  Eine Auswahl, die eine frühere Version für ein Gerät mit nur einem der
  beiden angelegt hat, wird einmal entfernt, außer sie wurde in Home
  Assistant geändert. Die Schaltpunkte des
  aktiven Programms (Tag, Uhrzeit, Betriebsart, Sollwert, Lüfter) stehen im
  Attribut `switch_points` der Auswahl Aktives Zeitprogramm (vom Recorder
  ausgenommen); ein fehlerhaftes Programm zeigt keine. Programmnamen sind nicht
  im Gerät gespeichert, deshalb werden keine gezeigt.
- **Sensoren der Zeitprogramme:** je einer für Programm 1 und Programm 2, wenn
  das Gerät sie anbietet (die Apps zeigen diese beiden); er
  zeigt die Betriebsart, die das Programm gerade setzt (`off` vor dem ersten
  Schaltpunkt eines Tages), mit den Schaltpunkten, der geplanten Temperatur und
  Lüfterstufe, ob es das aktive Programm ist und ob es sich ändern lässt. Ein
  Programm mit einem Schaltpunkt in unbekannter Form erhält keinen Sensor.
  Sensoren der Programme 3 bis 9, die eine frühere Version angelegt hat,
  werden einmal entfernt, außer sie wurden in Home Assistant geändert (Name,
  Entitäts-ID, Symbol, Bereich, Labels, ausgeschaltet oder ausgeblendet); ein
  so geänderter bleibt als nicht verfügbare Entität und lässt sich unter
  **Einstellungen → Geräte & Dienste → Entitäten** löschen.

### Schaltpunkte ändern

Die Schaltpunkte eines Programms lassen sich unter **Konfigurieren →
Zeitprogramme Heizung und Warmwasser** (derselbe Dialog wie für die
Heizungsprogramme) und mit der Aktion `set_switch_points` an einem Sensor eines
Zeitprogramms ändern. Ein Schaltpunkt enthält eine Betriebsart und, je nach
Betriebsart, eine Temperatur und eine Lüfterstufe; in der Aktion wird seine
Stufe als `<mode> [<temperature>] [<fan speed>]` geschrieben, zum Beispiel
`cool 24.0 auto`, `fanOnly low` oder `off`. Jede Einstellung gilt bis zum
nächsten Schaltpunkt desselben Tages; vor dem ersten Schaltpunkt eines Tages
ist das Gerät aus. Endet der Vortag mit eingeschaltetem Gerät, enthält die
geschriebene Woche für diesen Tag ein ausdrückliches `off` um 00:00.

- Ein Programm wird nur zur Änderung angeboten, wenn das Gerät es als
  beschreibbar meldet und die Programmkonfiguration
  (`switchPrograms/configuration`) lesbar ist; die Konfiguration beschreibt
  nur, ihre eigene Schreibkennung spielt keine Rolle. Die Betriebsarten, ihr
  Temperaturbereich (in °C, wenn keine Einheit angegeben ist) und die
  Lüfterstufen kommen aus dieser Konfiguration; die Anzahl der Schaltpunkte
  insgesamt und je Tag sowie das Zeitraster aus dem Programm, sonst aus der
  Konfiguration. Ohne diese Angaben wird das Programm gezeigt, aber nie
  geändert.
- Eine Temperatur ist genau dort nötig, wo eine Betriebsart einen Bereich
  meldet, innerhalb dieses Bereichs und auf seiner Schrittweite (der
  konfigurierten Schrittweite, sonst ganze Grad), und nur in Celsius. Eine
  Lüfterstufe nur aus der Liste der Betriebsart. `off` hat
  keins von beiden. `internalCleaning` wird nie angeboten. Eine Woche ganz ohne
  Schaltpunkt wird nicht gesendet; schalte stattdessen das Zeitprogramm aus.
- Die Änderung liest Programm und Konfiguration frisch, vergleicht das Programm
  direkt vor dem Senden noch einmal, sendet die ganze Woche einmal als
  `{"switchPoints": [...]}` und liest sie nach 1, 2, 4 und 8 Sekunden zurück.
  Nichts wird erneut gesendet; eine verlorene Antwort wird durch Lesen geklärt.
  Ein zwischenzeitlich geändertes Programm (zum Beispiel in der App) wird
  abgelehnt.
- Erwartet, an einer echten Anlage ungetestet: die Form eines Programms; sein
  Typ wird nicht geprüft, und ein Programm in anderer Form wird mit einem
  Hinweis in der Diagnose oder gar nicht gezeigt.

### Änderungen

Jede Änderung schreibt genau einen Pfad: ein frisches Lesen (bei einem Wechsel
der Betriebsart auch von Ein/Aus und Solarzustand), genau ein PUT auf den
eigenen Pfad der Funktion, ein Rücklesen nach 1, 2, 4 und 8 Sekunden, nie ein
zweites PUT. Eine Betriebsart bei ausgeschaltetem Gerät ergibt zwei Änderungen
(siehe unten). Bei einer Funktion aus einer Liste lesen das frische Lesen und das
Rücklesen diese Liste erneut, so wie die Apps die Liste nach einer Änderung neu
laden; der eigene Pfad der Funktion wird nur geschrieben. Werte
außerhalb der gemeldeten Grenzen, neben der Schrittweite oder nicht in
`allowedValues` werden abgelehnt, bevor etwas gesendet wird. Eine Einstellung,
die das Gerät mit `used=false` meldet, wird abgelehnt; `available=false`
entfernt das Bedienelement.

- **Wechsel der Betriebsart bei ausgeschaltetem Gerät:** wird gesendet, so wie
  die Apps es tun; die Klima-Entität schaltet das Gerät danach mit einer zweiten
  Änderung ein, sodass es in der gewählten Betriebsart startet. Ein Gerät, das
  eine im Aus-Zustand gesetzte Betriebsart erst im Betrieb meldet, wird
  trotzdem eingeschaltet, und die Betriebsart wird noch einmal gelesen; weicht
  sie dann noch ab, wird die Änderung als nicht bestätigt gemeldet. Eine
  fehlende Ein/Aus-Lesung sperrt keinen Wechsel der Betriebsart; das Gerät wird
  dann nicht eingeschaltet.
- **Betriebsart mit Temperatur in einem Aufruf:** wird abgelehnt; ändere beides
  getrennt.
- **Solarbetrieb:** Solange `/pv/enable` `on` liefert, werden die Betriebsarten
  Automatik und Heizen abgelehnt. Ohne lesbaren Solarzustand wird nichts
  gesperrt. Wo das Gerät `/pv/enable` als beschreibbar mit den Werten `on` und
  `off` meldet, schaltet der deaktivierte Schalter **Solarbetrieb** ihn ein und
  aus (ein PUT, zurückgelesen wie jede andere Änderung; erwartet, an einem
  echten Gerät ungetestet). Nach dem Ausschalten lassen sich Automatik und
  Heizen wieder wählen: Ein Wechsel der Betriebsart liest den Solarzustand
  immer frisch. Die PV-Inbetriebnahme wird nie geschrieben: Ihr Status (und
  ihr Schalter, wo das Gerät ihn beantwortet) wird nur gezeigt; ihre
  Einstellungen mit Adresse und Port des Wechselrichters und die Angaben zum
  Wechselrichter werden nie gelesen. An
  einem Heizungs-Gateway mit PV-Modul bleibt derselbe Pfad ein Messwert.
- Eine Änderung, die gesendet, aber nicht rechtzeitig bestätigt wurde, zeigt
  eine eigene Meldung; sie kann noch wirksam werden und wird nicht erneut
  gesendet.

### Diagnose

`pointt_air_conditioners` nennt für jedes Gerät die erkannte Familie, den
Erkennungszustand, die Aktualität, lesbare und fehlende Pfade, beschreibbare
Pfade, angebotene Bedienelemente, die Anzahl der aufgeführten Funktionen, ob
das aktive Programm gelesen wurde, und die Anzahl gesendeter und abgelehnter
Änderungen. `lists` nennt für jede Liste (`standard`, `advanced`,
`schedule`, `solar`), wie sie geantwortet hat (`read`, `refused`,
`unanswered`), wie viele Einträge sie nennt und mit Wert enthält, deren Typen
und unbekannte Feldnamen, wann sie zuletzt gelesen wurde und in `members` für
jeden enthaltenen Eintrag Typ, Einheit, Grenzen, Schrittweite,
Schreibkennung, Anzahl der Auswahlwerte und ob ein Wert mitkam (nicht den
Wert); `value_sources` nennt die Pfade aus einer Liste, die einzeln gelesenen
und die aus einer Liste ohne Antwort gehaltenen (`held`), `own_path_reads` die
Pfade, die in jedem Zyklus einzeln gelesen werden. `programs_read` zählt die Programme mit aktuellem Messwert,
`program_edit_issues` nennt, warum sie sich nicht ändern lassen (zum Beispiel
`program_configuration_missing`, `program_limits_missing`,
`program_modes_unknown`, `point_out_of_range`, `not_writable`), oder
`editable`, und `program_writes` zählt die Programmänderungen (`sent`,
`confirmed`, `refused`, `failed`). Werte, Programm-IDs oder -Namen,
Seriennummern und Kennungen sind nicht enthalten.
