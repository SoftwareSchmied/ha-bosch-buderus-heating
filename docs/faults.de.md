# Störungen und Meldungen

Bosch/Buderus Home Comfort liest aktuelle PointT-Meldungen, ohne sie zu ändern
oder zu quittieren. Maßgeblich bleiben das Display des Geräts und die
Serviceinformationen des Herstellers.

## Entitäten

- **Anlagenstörung** ist eingeschaltet bei einer Störung, einer kritischen
  Störung oder einer Meldung eines Raumreglers, deren Klasse unbekannt ist.
  Warnungen und Wartung allein lassen sie ausgeschaltet. Wie eine numerische
  Klasse gelesen wird, hängt von der Art des Gateways ab (siehe
  [Meldungsklassen](#meldungsklassen)). Bei einem Raumregler lässt sie auch eine
  Meldung, die für den Installateur gedacht ist, ausgeschaltet (siehe
  [Anzeigeebenen bei Raumreglern](#anzeigeebenen-bei-raumreglern)).
- **Aktive Störungen** zählt die Meldungen, für die Anlagenstörung steht, und
  stellt begrenzte Details in seinem Attribut `faults` bereit.
- **Aktive Meldungen** zählt jede aktuelle Warnung, Wartungsmeldung, Störung,
  kritische Störung und unbekannte Meldung. Sein Attribut `faults` listet nach
  den aktuellen Einträgen auch die Verlaufseinträge auf, die das Gateway meldet
  (siehe [aktuelle Einträge und
  Verlaufseinträge](#aktuelle-einträge-und-verlaufseinträge)), und
  `history_count` zählt sie.
- **Anlagenmeldungen** löst die Ereignisse `appeared` und `resolved` aus. Die
  Entität bleibt während eines Cloud-Ausfalls verfügbar, weil ein Ereignis
  keinen Wert hat, der veralten könnte, und ohne Cloud meldet sie die Ereignisse
  der lokalen Fehlerliste.

Details können Code, Untercode, normalisierte Schwere, Komponentenklasse,
Zusammenfassung und die erste Beobachtung durch Home Assistant enthalten.
Höchstens 25 Einträge hängen am Zustand einer Entität; `truncated: true` zeigt
weitere Einträge an.

Raumregler der Plattform RRC 2.0 melden die Störungen ihrer Funkgeräte mit dem
Anzeigecode A84; bekannte Ursachencodes bekommen eine eigene Zusammenfassung
(zum Beispiel „Batterie eines Funkgeräts schwach“ oder „Ventil eines
Heizkörperthermostats zu schwergängig“), andere „Störung eines Funkgeräts (Code
…)“. Ursachencodes für einen zu niedrigen Wasserdruck lauten „Wasserdruck zu
niedrig“. Diese Regler bekommen außerdem die binären Sensoren **Verriegelnde
Störung**, **Blockierende Störung**, **Wartung fällig** und **Nachfüllen
erforderlich**; siehe
[Raumregler](room-controllers.md#system-störungen-und-wartung). Die Texte sind
erwartet, an einem echten Regler nicht getestet.

Der Störungscode 3161 lautet „Batterie eines Funkgeräts schwach (beobachtet an
einem CR 20 RF)“. Er ist an einem CR 20 RF belegt: Ein Nutzer hat dessen
Batterien gewechselt, und der Code verschwand aus den aktiven Störungen.

Eine Wartungsmeldung, Warnung oder Information ohne eigenen Text wird nach ihrer
Art benannt, zum Beispiel „Wartungsmeldung (Code 1234)“ oder „Warnung (Code
5000)“, nie „Unbekannte Störung“. Nur eine Störung oder eine Meldung eines
Raumreglers mit unbekannter Klasse lautet „Unbekannte Störung (Code …)“. Eine
Zeile der Fehlerliste eines Geräts, die statt eines numerischen Codes einen
Fehlertyp nennt, lautet „Gerätefehler (…)“ mit diesem Typ, zum Beispiel
„Gerätefehler (defectiveTempSensor)“, und hat keinen Link zur Codesuche.

### Meldungsklassen

Eine Meldung trägt ihre Klasse (`fc`), entweder als Name wie `WARNING` oder
`FATAL` oder als Zahl. Namen behalten überall ihre Bedeutung. Zahlen werden je
nach Art des Gateways gelesen:

| Klasse | K30, K40, iCom, WDDW2 und Wasserenthärter | Raumregler (RRC 2.0) |
|---|---|---|
| 1–6 | Störung (`locking`) | Störung auf Anzeigeebene 8 |
| 7–12 | Störung (`blocking`) | Störung auf Anzeigeebene 8 |
| 13–16 | Warnung | Störung auf Anzeigeebene 8 |
| 17–20 | Wartungsmeldung | 18 und 20 Wartung; 17 und 19 eine Störung auf Anzeigeebene 8 |
| 21 und höher | allgemeine Meldung (`generic_error`), eine Warnung | Störung auf Anzeigeebene 8 |
| fehlt, keine Zahl, 0 oder kleiner | Warnung, markiert mit `class_unknown` | Störung auf Anzeigeebene 8, sonst Information |

Bei jedem Gateway außer einem Raumregler ändert die Anzeigeebene die Klasse
nicht: Die echte Störung 6249 einer K40 kam mit Klasse 12 und Anzeigeebene 4 und
ist eine Störung. Eine Meldung ohne brauchbare Klasse ist dort eine Warnung: Sie
wird in **Aktive Meldungen** aufgeführt und löst ein Ereignis mit der Schwere
`warning` aus, schaltet aber Anlagenstörung nicht ein. Ihr Eintrag trägt
`class_unknown: true`, ihre Zusammenfassung lautet „Warnung, Klasse unbekannt
(Code …)“, und sie behält den Link zur Codesuche. Meldungen, die eine frühere
Version gespeichert hat, übernehmen ihre neue Klasse mit der ersten
vollständigen Abfrage, ohne neues Ereignis.

Eine allgemeine Meldung (Klasse 21 und höher oder der Name `GENERIC_ERROR`)
ist wie in der App eine Warnung: Sie wird in **Aktive Meldungen** aufgeführt,
löst ein Ereignis mit der Schwere `warning` aus und schaltet Anlagenstörung
nicht ein. Ihre Zusammenfassung lautet „Allgemeine Meldung (Code …)“. Bei
einem Klimagerät bleiben die Klassen 19 und 20 eine Störung (das WLAN-Modul,
siehe unten); 21 und höher ist auch dort eine allgemeine Meldung. Eine
allgemeine Meldung, die eine frühere Version als Störung gespeichert hat,
übernimmt die Warnung mit der ersten vollständigen Abfrage, ohne neues
Ereignis.

### Aktuelle Einträge und Verlaufseinträge

Manche Gateways führen auch Meldungen auf, die beendet sind, markiert mit dem
Feld `act`: `A` ist aktuell, `H` ist Verlauf. Ein Verlaufseintrag bleibt im
Attribut `faults` von **Aktive Meldungen** mit `state: history` aufgeführt,
zählt aber nicht in dessen Zustand, schaltet Anlagenstörung nicht ein, löst kein
Ereignis aus und erscheint nicht in der Glocken-Benachrichtigung. Eine aktuelle
Meldung, die zu einem Verlaufseintrag wird, löst ein `resolved`-Ereignis aus;
eine, die wieder aktuell ist, löst erneut `appeared` aus, als neuer Vorfall:
`first_seen` ist der Zeitpunkt, zu dem Home Assistant sie wieder als aktuell
gesehen hat, und `occurred_at` die Zeit ihres neuen Eintrags, nicht die des
beendeten Eintrags. Versionen vor 0.9.3 zeigten Verlaufseinträge als
aktuell: Nach dem Update endet jeder von ihnen einmal mit einem
`resolved`-Ereignis. Melden die Cloud und die [lokale
Fehlerliste](#lokale-fehlerliste) beide einen Eintrag, ist er aktuell, solange
einer von beiden ihn als aktuell meldet: Er endet, sobald beide ihn als Verlauf
führen (oder die Cloud ihn nicht mehr aufführt), und eine Störung, die bei einem
von beiden wiederkehrt, erscheint sofort wieder. Ohne Cloud oder solange die
Cloud keine eigene Störungsquelle hat (siehe [lokale
Fehlerliste](#lokale-fehlerliste)), entscheidet allein das `act` der lokalen
Liste.

- iCom-Gateways (KM200 und andere): Nur `A` ist aktuell; jeder andere Wert ist
  Verlauf.
- Jedes andere Gateway außer Raumreglern (K30, K40, WDDW2, Wasserenthärter): `H`
  ist Verlauf; `A` oder kein `act` ist aktuell. Jeder andere Wert bleibt
  aktuell, und der Eintrag trägt `unknown_act` mit dem gemeldeten Wert (oder
  `other` für einen Wert, der kein kurzer Text und keine Zahl ist).
- Raumregler: `act` wird ignoriert; jeder Eintrag ist aktuell.

Jeder Eintrag nennt außerdem seine Anzeigeebene als `display_level`: `user` (8),
`installer` (4), `expert` (2), `hidden` (0) oder `unknown` (fehlt oder ein
anderer Wert). Die Anzeigeebene ist nur eine Information und blendet nie eine
Meldung aus. Die Diagnose zählt bei jedem Gateway die Verlaufseinträge unter
`history` und die aktuellen Meldungen unterhalb der Ebene des Nutzers unter
`below_user_display_level`. Anders als die Apps HomeCom Easy und MyBuderus, die
nur Meldungen für den Nutzer zeigen (Anzeigeebene 8), führt die Integration jede
Meldung auf und kennzeichnet ihre Anzeigeebene. Außer bei Raumreglern (siehe
[unten](#anzeigeebenen-bei-raumreglern)) zählt eine Meldung auf einer anderen
Ebene trotzdem als Problem: Die echte Störung 6249 einer K40 kam mit Ebene 4.

### Sammelalarm einer iCom-Anlage an einem CAN-Bus

Ein iCom-Gateway, das den Bus CAN meldet, hat keine Meldungsliste; seine Anlage
meldet einen Sammelalarm (`/systemStates/summaryAlarm`). Nur der exakte Wert
`ON` ist eine aktive Störung: eine Störung ohne Code, mit der Zusammenfassung
„Sammelalarm der Anlage: die Details zeigt das Display des Reglers“. Jeder
andere Wert (auch `on` oder `OFF`), ein leerer oder ein fehlender Messwert ist
keine Störung, und zwei Messwerte ohne den Alarm beenden ihn. Es gibt nichts zu
quittieren. Kein anderes Gateway liest diesen Pfad (erwartet, an einer echten
Anlage nicht getestet).

### Anzeigeebenen bei Raumreglern

*Erwartet, nicht getestet.* Eine Meldung trägt eine Anzeigeebene: 8 ist für den
Nutzer gedacht, 0 wird nicht angezeigt, 2 ist für Experten und 4 für
Installateure gedacht. Bei einem Raumregler der Plattform RRC 2.0 zählt eine
Meldung mit einer numerischen Klasse außer 18 und 20 und einer ausdrücklichen
Ebene 0, 2 oder 4 als *Information*: **Aktive Meldungen** und die Diagnose
führen sie weiterhin auf (die Diagnose zählt sie als
`below_user_display_level`), und Anlagenmeldungen meldet sie, aber sie schaltet
Anlagenstörung nicht ein, zählt nicht als aktive Störung und erscheint nicht in
der Glocken-Benachrichtigung. Eine Meldung ohne Anzeigeebene oder mit einer
anderen Ebene als 0, 2, 4 oder 8 ist ebenfalls Information, auch mit Klasse
18 oder 20. Eine Meldung ohne brauchbare Klasse ist auf Ebene 8 eine Störung
und auf jeder anderen Ebene Information. Klasse 12 folgt dieser Regel wie jede
andere Zahl; benannte Klassen behalten ihre Bedeutung, und 18 oder 20 bleiben
auf den Ebenen 0, 2, 4 und 8 Wartung. Welche Ebenen ein TC100.2 oder ein CT200 sendet, muss
an einem echten Regler noch bestätigt werden.

## Wo finde ich Störungen?

Die Glocken-Benachrichtigung ist kein Archiv: Sobald sie entfernt wird oder nach
einem Neustart von Home Assistant ist sie weg. Die Störungen selbst bleiben an
zwei Stellen verfügbar.

### Aktuelle Störungen

Öffne die Entität **Aktive Störungen** (englisch: „Active faults“) und klappe
die Attribute auf. Das Attribut `faults` listet jede aktuelle Störung auf mit:

| Feld | Bedeutung |
|---|---|
| `code`, `subcode` | Störungscode und Untercode, wie die Anlage sie meldet |
| `severity`, `severity_label` | `fault`, `critical` oder `unknown`, mit übersetzter Bezeichnung |
| `component` | Meldende Komponentenklasse oder `unknown` |
| `summary` | Kurze Beschreibung bei geprüften Codes; sonst die Art der Meldung mit ihrem Code, etwa „Unbekannte Störung (Code …)“ oder „Wartungsmeldung (Code …)“, ohne erfundene Erklärung |
| `first_seen` | Wann Home Assistant die Störung zuerst gesehen hat |
| `occurred_at`, `time_source` | Von der Anlage gemeldete Zeit, falls vorhanden, und woher die Zeit stammt |
| `display_level`, `state` | Anzeigeebene (`user`, `installer`, `expert`, `hidden`, `unknown`) und `active` oder `history` |
| `class_unknown`, `unknown_act` | Nur wenn gesetzt: keine brauchbare Klasse (eine markierte Warnung), ein unbekannter `act`-Wert |

`status` wiederholt die Zusammenfassung des ersten Eintrags. **Aktive
Meldungen** hat dasselbe Attribut für alle aktuellen Meldungen, einschließlich
Warnungen und Wartungsmeldungen, und ergänzt `severity_counts`. In einer
Vorlage:

```jinja
{{ state_attr('sensor.heating_active_faults', 'faults') }}
```

### Vergangene Störungen

**Anlagenmeldungen** ist eine Ereignis-Entität. Sie löst `appeared` aus, wenn
eine Meldung zum ersten Mal gesehen wird, und `resolved`, sobald ihr Ende
bestätigt ist. Jedes Ereignis trägt `event_type`, `code`, `subcode` (wenn
gemeldet), `summary`, `severity`, `severity_label`, `component`, `observed_at`,
`time_source` und, wenn die Anlage eine Zeit meldet, `occurred_at`. Sie deckt
jede Meldungsklasse ab; filtere also nach `severity`, wenn du nur Störungen
willst.

Der Verlauf der Entität und das Logbuch zeichnen jedes Ereignis mit seiner Zeit
auf, und jeder aufgezeichnete Zustand behält diese Details als Attribute. Sie
reichen so weit zurück, wie der Recorder von Home Assistant Daten aufbewahrt,
standardmäßig 10 Tage (`purge_keep_days` in der
[Recorder-Konfiguration](https://www.home-assistant.io/integrations/recorder/)).
Die Integration führt keinen eigenen Störungsverlauf.

Um die Entitäts-ID zu finden, öffne **Einstellungen → Geräte & Dienste →
Entitäten** und suche nach „Anlagenmeldungen“ (englisch: „System
notifications“).

### Dauerhaft aufzeichnen

Die folgende Automation schreibt jedes Ereignis als lesbaren Logbucheintrag und
sendet es als Push-Benachrichtigung; ersetze die Beispiel-Entitäts-ID durch
deine. Auch Logbucheinträge werden mit dem Recorder bereinigt. Eine
Push-Benachrichtigung bleibt auf dem Handy, und ein Benachrichtigungsziel der
[File-Integration](https://www.home-assistant.io/integrations/file/) kann
dieselbe Nachricht an eine Datei anhängen.

```yaml
automation:
  - alias: "Record heating notifications"
    triggers:
      - trigger: state
        entity_id: event.heating_system_notifications
        # Not when the entity returns from unavailable or unknown, for example
        # after a restart: that shows the last event again, not a new one.
        not_from:
          - unavailable
          - unknown
    actions:
      - variables:
          text: >-
            {% set info = trigger.to_state.attributes -%}
            {{ 'Appeared' if info.event_type == 'appeared' else 'Resolved' }}:
            {{ info.summary }}
            {%- if info.code %} [code {{ info.code }}
            {%- if info.subcode %}, subcode {{ info.subcode }}{% endif %}]{% endif %}
      - action: logbook.log
        data:
          name: "Heating"
          entity_id: event.heating_system_notifications
          message: "{{ text }}"
      - action: notify.notify
        data:
          title: "Heating notification"
          message: "{{ text }}"
```

### Codes entschlüsseln

Bei geprüften Codes enthält `summary` bereits eine kurze Beschreibung.
Unbekannte Codes werden ohne erfundene Erklärung angezeigt.

Diese Codes haben eine kurze, eigenständig formulierte Zusammenfassung ihrer
dokumentierten Bedeutung, jeweils nur bei der Art von Gateway, zu der sie
gehören:

- 5061 bei jedem Gateway: eine kritische Sicherheitsstörung der Wärmepumpe (den
  Aufstellraum verlassen, dort keine elektrischen Geräte schalten,
  Lüftungsöffnungen frei halten, einen Fachbetrieb rufen). Sie ist immer
  **kritisch**, unabhängig von ihrer Klasse oder Anzeigeebene.
- Wärmepumpencodes mit Ursprung 8 bei K30-, K40- und iCom-Gateways: 1018, 5011,
  5012, 5014, 5017, 5018, 5050, 5051, 5056, 5057, 5059 (austretendes brennbares
  Gas), 5060 (Notbetrieb mit dem elektrischen Zuheizer), 5062, 5063, 5065, 5068,
  5070 (dauerhafte Sicherheitsabschaltung) und 5071.
- Einzelraumregelung bei K30-, K40- und iCom-Gateways: 1300–1304, 1311–1314,
  1321–1324, 1331–1334, 1341–1344 und 1351–1354. Das sind immer Warnungen. Bei
  K30- und K40-Gateways sind, wie in der App, auch die Codes zwischen den
  Gruppen (1305–1310 und so weiter bis 1350) Warnungen, mit der
  Zusammenfassung „Einzelraumregelung: Meldung (Code …)“; bei iCom-Gateways
  behalten sie ihre Klasse und bekommen keine Zusammenfassung.
- Raumregler (RRC 2.0), außer mit dem Anzeigecode A84: 1180, 2983, 5103, 5135,
  5152, 5165, 5453, 5480, 5481, 5485, 5489 und 5514; alle außer 5489 ergänzen
  „ggf. Fachbetrieb hinzuziehen“.
- Wasserenthärter: die Anzeigecodes E1 bis E10 (erwartet, nicht getestet).
- Warmwasserbereiter (WDDW2): die Anzeigecodes, die bei jeder Art von
  Warmwasserbereiter, die sie verwendet, dieselbe Bedeutung haben: E01 bis E05,
  E07 bis E11, E13 bis E22, E24, EA2 bis EA5, A0, A2 bis A6, A8, A9, AA, AD, BB,
  BC, C1 bis C3, C5, C7 bis C9, CA, CE, CF, E0, E5, E7, E9, EA, EB, ED, EE, EF,
  F2, F3, F9 und FA (erwartet, nicht getestet). Das Gateway sagt nicht, welche
  Art von Warmwasserbereiter es ist; ein Code mit verschiedenen Bedeutungen bei
  verschiedenen Arten (zum Beispiel E1 oder A1) bekommt deshalb keine
  Zusammenfassung.
- Klimageräte mit eigenem PointT-Gateway: ein Kältemittelleck (Anzeigecode
  EHC1 oder EHC2, immer **kritisch**) und die Klassen 19 und 20, eine Störung
  des WLAN-Moduls (die AUX-Taste am Innengerät länger als 10 Sekunden
  drücken; bleibt die Störung, den Fachbetrieb verständigen); ein
  Kältemittelleck hat Vorrang (erwartet, nicht getestet).

Die Stufe folgt weiterhin der Klasse (siehe
[Meldungsklassen](#meldungsklassen)), außer bei 5061, den Gruppen der
Einzelraumregelung und einem Kältemittelleck eines Klimageräts. Schlage sie in der offiziellen
[Bosch-Fehlercode-Suche](https://www.bosch-homecomfort.com/de/de/wohngebaeude/service-und-support/bosch-fehlercode-suche/)
nach, die mögliche Ursachen und Abhilfen nennt, oder im Kapitel zur
Störungsbehebung der Installations- und Serviceanleitung deines Geräts, das die
vollständige Liste enthält. Maßgeblich bleibt das Display des Geräts.

Bei einer Störung mit einem Code ohne geprüfte Zusammenfassung tragen die
Störungsentitäten das Attribut `code_search_url` mit dem Link dieser Suche: der
binäre Störungssensor, die Einträge des Sensors der Störungsliste und das
Störungsereignis. Die oben aufgeführten Zusammenfassungen
behalten den Link ebenfalls, auch bei einer Warnung oder
Wartungsmeldung, und ebenso eine Warnung, deren Klasse unbekannt ist. Bei den
übrigen geprüften Codes (etwa 6249) und bei anderen Wartungs-, Warn- und
Informationsmeldungen fehlt das Attribut. Die Integration führt keine
Codetabelle des Herstellers.

## Glocken-Benachrichtigungen in Home Assistant

Benachrichtigungen über Störungen sind standardmäßig eingeschaltet. Öffne
**Konfigurieren**, dann **Benachrichtigungen**, um sie für eine Anlage
auszuschalten. Bei mehreren Anlagen wähle diejenigen aus, für die du
Benachrichtigungen möchtest. Diese lokale Einstellung bleibt erreichbar, während
die Integration offline ist, und wirkt ohne Neuladen und ohne zusätzliche
Cloud-Anfrage. **Urlaubszeiten verwalten** bleibt ein eigener Menüpunkt der
Konfiguration.

Jede Anlage hat eine Benachrichtigung mit ihren aktiven Störungen, kritischen
Störungen und Meldungen mit unbekannter Klasse, passend zum Sensor
Anlagenstörung. Warnungen und Wartung allein erzeugen keine
Glocken-Benachrichtigung.

Die Option **Warnungen und Wartungsmeldungen auch in der
Glocken-Benachrichtigung anzeigen** im selben Dialog, standardmäßig
ausgeschaltet, ergänzt die Warnungen und Wartungsmeldungen aller Anlagen. Für
sie gelten dieselben Regeln wie für Störungen: dieselben Details, dasselbe
Entfernen und dieselbe bestätigte Behebung. Störungen stehen zuerst; mit
Warnungen oder Wartungsmeldungen spricht der Titel von Meldungen statt von
Störungen. Eine Störung nach einer entfernten Warnung zeigt die Benachrichtigung
erneut. Eine Änderung der Option wirkt sofort; das Ausschalten entfernt eine
Benachrichtigung, die nur Warnungen oder Wartung zeigte. Eine entfernte Warnung
oder Wartungsmeldung bleibt entfernt, wenn die Option aus- und wieder
eingeschaltet wird, solange sie noch gemeldet wird. Hat eine Benachrichtigung
einmal eine Warnung oder Wartungsmeldung aufgeführt, sprechen auch ihre anderen
Texte von Meldungen: Wenn alles beendet ist, lautet sie „Meldungen erledigt“
statt „Störungen behoben“, und Einträge, deren aktueller Status nicht bestätigt
ist, sind „zuletzt gemeldete Anlagenmeldungen“. Die Details enthalten bekannte
Beschreibungen und Codes, mit einem Link zur Geräteseite. Unbekannte Codes
bekommen keine erfundene Erklärung.

Die Benachrichtigung wird nur aktualisiert, wenn sich ihr Inhalt ändert. Wenn du
sie entfernst, werden dieselben Vorfälle über folgende Abfragen und Neustarts
von Home Assistant hinweg unterdrückt. Wird nur ein Teil dieser entfernten Liste
behoben, entsteht sie nicht neu. Ein neuer Vorfall, eine Wiederkehr nach
bestätigter Behebung oder eine höhere Schwere kann die Benachrichtigung wieder
anzeigen. Das Ausschalten der Option entfernt die Benachrichtigung; schaltest du
sie ausdrücklich wieder ein, werden verbleibende Störungen angezeigt.

Nach zwei vollständigen, gültigen Bestätigungen, dass alle gemeldeten Störungen
beendet sind, wechselt eine noch sichtbare Benachrichtigung zu einer Meldung
über die Behebung. Codes, Untercodes und bekannte Beschreibungen bleiben in
dieser Meldung verfügbar. Sind nur einige Störungen beendet, erscheinen aktive
Störungen und bestätigte Behebungen in getrennten Abschnitten. Eine Störung, die
mit geänderter Einstufung weiter gemeldet wird, etwa als Warnung, bleibt
gesondert gekennzeichnet, bis ihr Fehlen bestätigt ist.

Jeder Eintrag zeigt, wann Home Assistant ihn zuerst erkannt hat; behobene
Einträge zeigen außerdem, wann Home Assistant die Behebung bestätigt hat. Das
sind Beobachtungszeiten, nicht die genauen Start- oder Reparaturzeiten des
Geräts. Die Zeitzone von Home Assistant und der UTC-Versatz zu jeder Beobachtung
unterscheiden wiederholte Stunden bei einer Zeitumstellung. Eine Wiederkehr
desselben Codes behält ihre eigenen Beobachtungszeiten.

Die sichtbare Meldung behält die letzten 25 behobenen Vorfälle, mit der Anzahl
älterer weggelassener Einträge. Diese Details existieren nur im Speicher für
diese Meldung und werden gelöscht, wenn sie entfernt wird, Benachrichtigungen
ausgeschaltet werden oder die Integration entladen oder Home Assistant neu
gestartet wird. Das ist kein dauerhaftes Störungsarchiv. Eine entfernte
Benachrichtigung wird nicht neu erzeugt, nur um eine Behebung zu melden.
Meldungen über eine Behebung werden nach einem Neustart von Home Assistant nicht
wiederhergestellt. Bereits verlorene Details aus einer älteren Version lassen
sich durch ein Update nicht wiederherstellen.

Gehaltene Störungen, deren aktueller Status sich nicht vollständig bestätigen
ließ, werden ausdrücklich als zuletzt gemeldete Störungen beschrieben. Fehlende,
ungültige oder fehlgeschlagene Antworten belegen nie eine Behebung.
Benachrichtigungen verwenden den vorhandenen Tracker, die Abfrageintervalle und
die Regeln zur Bestätigung durch Abfragen und quittieren oder setzen am Gerät
nichts zurück.

Glocken-Benachrichtigungen und ihr Entfernen gelten für alle Benutzer von Home
Assistant. Ihr Text verwendet die Systemsprache von Home Assistant, während der
Konfigurationsdialog der Sprache des Benutzerprofils folgt. Jede Sprache der
Integration ist verfügbar. Push-Benachrichtigungen auf das Handy bleiben über
deine eigenen Automationen möglich.

Nur undurchsichtige Fingerabdrücke der Vorfälle, entfernte Schweregrade und die
Revision der lokalen Option werden im privaten Speicher von Home Assistant
ergänzt. Dabei werden keine Cloud-Antworten, Gerätekennungen oder Tokens
gespeichert. Die vorhandenen Sensoren und Lebenszyklus-Ereignisse bleiben
unabhängig von dieser Option verfügbar.

## Neustarts, unterbrochene Schreibvorgänge und Wiederherstellung

Ein normales Herunterfahren von Home Assistant schreibt ausstehende Zustände von
Störungen und entfernten Benachrichtigungen. Nach einem Neustart werden
wiederhergestellte aktive Störungen als unbestätigt gekennzeichnet, bis neue
Abfragen ihren aktuellen Zustand feststellen. Ein Neustart erhält keine
teilweise abgeschlossene Prüfung auf Behebung: Zwei vollständige, gültige
Abfragen sind weiterhin nötig.

Zustandsschreibvorgänge werden kurz verzögert und verwenden den Speicher-Helfer
von Home Assistant, der eine temporäre Datei schreibt, bevor er das Ziel
ersetzt. Ein abrupter Abbruch des Prozesses stellt die zuletzt abgeschlossenen
Dateien wieder her. Waren ein Entfernen oder ein neuer Vorfall noch nicht
geschrieben, kann die Benachrichtigung erneut erscheinen und ihre erste
Beobachtungszeit zurückgesetzt werden. Dieselbe Einschränkung gilt nach einem
fehlgeschlagenen Schreiben auf die Festplatte. Die beiden Speicher sind keine
gemeinsame atomare Transaktion. Fehlender oder nicht lesbarer lokaler Speicher
verhindert keine neue Störungserkennung über die Cloud, kann aber keine
Informationen wiederherstellen, die nie gespeichert wurden.

Geprüft ist das durch Beenden des Prozesses bei jedem Schritt eines Schreibens
und mit beschädigten oder nicht schreibbaren Dateien, nicht mit einem echten
Stromausfall oder einem ausfallenden Speicher-Controller.

## Lokale Fehlerliste

Mit einem lokalen Zugang ist die lokale Fehlerliste des Gateways
(`/notifications`) eine zweite Quelle derselben Störungen. Sie wird ohnehin jede
Minute gelesen und verwendet dieselben Felder wie die Cloud; eine Störung, die
beide melden, erscheint also einmal und löst ein Ereignis aus. Eine Störung, die
nur die lokale Liste meldet, erscheint ebenfalls.

Eine Störung endet erst, wenn jede beteiligte Quelle ihr Fehlen in zwei neuen,
vollständigen Messungen bestätigt. Eine verspätete oder wiederholte lokale
Messung ist kein neuer Beleg und ändert nichts, und ein lokaler Zugang, der
nicht bereit ist, bestätigt bis zu seiner nächsten neuen Messung nichts. Eine
kurze Pause des lokalen Zugangs (zum Beispiel nach einem Serverfehler des
Gateways) zählt nicht als nicht bereit: Wie die Werte bleibt die zuvor gelesene
Liste innerhalb ihres Höchstalters von 15 Minuten gültig (mindestens drei
Messungen), sodass die Störungsentitäten ohne Cloud ihren Zustand behalten
(#168). Solange eine Quelle eine Störung noch meldet, gilt die Anzeige
als bestätigt. Die lokale Liste springt nie für eine nicht lesbare Cloud-Abfrage
ein: Sie deckt nur die anlagenweite Fehlerliste ab, nicht die übrigen
Störungsquellen der Cloud. Hat die Cloud keine eigene Störungsquelle, weil sie
nie eine geliefert hat (sie lehnt ihre Fehlerliste ab oder bietet keine an) oder
ihre Quellen nicht mehr existieren (siehe [Störungsquellen, die es nicht mehr
gibt](#störungsquellen-die-es-nicht-mehr-gibt)), ist die lokale Liste die
einzige Quelle dieser Störungen: Wie ohne Cloud endet eine von ihr gemeldete
Störung, sobald die Liste sie als Verlauf kennzeichnet oder sie in zwei neuen
Messungen nicht mehr aufführt, und eine Störung, die nur die Cloud kannte,
bleibt. Eine Cloud-Fehlerliste, die bisher nur keine Antwort bekommen hat (ein
Serverfehler, ein Anfragelimit, keine rechtzeitige Antwort oder eine fällige
Anmeldung), zählt weiter, solange die Cloud sie weiter liest: Bis sie antwortet,
ablehnt oder nicht gefunden wird, beendet die lokale Liste allein nichts, sodass
eine Störung, die die Cloud danach noch als aktuell meldet, nicht zwischendurch
endet und wieder erscheint.

Die lokale Liste ist beteiligt, solange sie neue Messungen liefert. Nach 15
Minuten ohne eine (oder drei lokalen Abfrageintervallen, wenn das länger ist),
zum Beispiel bei einem anhaltenden Netzwerkproblem, entscheidet wieder die Cloud
allein, wie ohne lokalen Zugang, bis zur nächsten lokalen Messung. Dieses Alter
wird unabhängig von Zeitumstellungen gemessen. Das Ausschalten oder Entfernen
des lokalen Zugangs gibt die Entscheidung sofort an die Cloud zurück, und ein
Gateway, das keine lokale Liste anbietet, überlässt sie von Anfang an der Cloud.
Nach einem Neustart von Home Assistant bleiben Störungen, die nur die lokale
Liste gemeldet hat, bis die lokale Liste ihr Fehlen bestätigt oder diese 15
Minuten lang schweigt; ein Neustart beendet sie also weder, noch wiederholt er
sie.

Ohne Cloud (ein ausgeschalteter Cloud-Zugang, auch wenn er ausgeschaltet wird,
während Home Assistant läuft, oder eine Cloud, die eine neue Anmeldung braucht
oder nicht antwortet, sobald der gespeicherte Bestand älter als 30 Tage ist,
siehe [Quellenauswahl](source-selection.de.md)) entscheidet die lokale Liste
allein, und die Störungsentitäten zeigen ihren Zustand nur, solange sie aktuell
ist. Ihre erste vollständige Messung setzt die bekannten Störungen ohne
Ereignisse; eine Störung endet nur, wenn die lokale Liste sie gemeldet hat und
sie dann darin fehlt, sodass eine Störung, die nur die Cloud kannte, bleibt, bis
die Cloud antwortet. Kehrt die Cloud zurück, macht sie mit diesen Störungen
weiter. Während die Cloud startet, zeigt die Anlage die übergebenen Störungen
unverändert weiter, höchstens 15 Minuten lang, sodass eine Störung, die sich in
dieser kurzen Zeit ändert, einmal gemeldet wird, von der Cloud. Solange eine
noch eingeschaltete Cloud eine neue Anmeldung braucht oder nicht antwortet (und
der gespeicherte Bestand neu genug ist), bleibt die Cloud zuständig: Die lokale
Liste beendet nie eine Störung, die sie gemeldet hat, und die Störungsentitäten
sind nicht verfügbar: nach einer abgelehnten Anmeldung sofort, ohne Antwort,
sobald der zuletzt bestätigte Zustand älter als seine Grenze ist (siehe
[Zeitverhalten und Zuverlässigkeit](#zeitverhalten-und-zuverlässigkeit)).

Die Glocken-Benachrichtigung folgt der lokalen Liste auf dieselbe Weise, wenn
die Anlage ohne Cloud angezeigt wird, mit derselben Benachrichtigungseinstellung
je Anlage. Eine Störung, die nur die Cloud kannte, bleibt darin als nicht
bestätigt, und eine Benachrichtigung, die du entfernt hast, wird für dieselben
Störungen nicht erneut angezeigt, wenn die Cloud übernimmt.

Die eigenen Fehlerlisten der Raumgeräte (`/devices/…/errors`, lokal gelesen, wo
ein Gateway sie anbietet) werden nur als zusätzliche Information angezeigt: Die
aktiven Einträge erscheinen im Attribut `device_errors` des Sensors der aktiven
Störungen, als Gerätenummer und Fehlertyp (zum Beispiel `defectiveTempSensor`).
Sie zählen nicht als Störungen und lösen weder ein Ereignis noch eine
Benachrichtigung aus. Angezeigt wird nur ein Eintrag, dessen Wert `active` ist
und dessen erlaubte Werte nur `active` und `inactive` sind; jeder andere Eintrag
(etwa ein Ventilstatus wie `valveTight`) nicht, weil seine Bedeutung als Fehler
nicht dokumentiert ist. An einem echten Gerät wurden sie noch nicht gesehen.

Wo die Cloud eine Fehlerliste eines Geräts anbietet, entscheidet dieselbe Regel,
welche Zeilen Störungen sind: Nur eine Zeile, deren Wert `active` ist und deren
erlaubte Werte (falls angegeben) nur `active` und `inactive` sind, ist eine
Störung. Jede andere Zeile, zum Beispiel ein Ventilstatus, ist keine Störung.
Die Störung wird nach dem Fehlertyp der Zeile benannt (`errorType` oder `type`
in einer älteren Form) und gehört zu ihrem Gerät: Derselbe Fehlertyp an zwei
Raumgeräten sind zwei Störungen. Eine Zeile, die aktiv ist, aber keinen
Fehlertyp nennt, zählt als fehlerhaft und bestätigt daher nie, dass die anderen
Störungen beendet sind. Diese Regeln folgen der dokumentierten Fehlerliste des
Gateways; an einer echten Cloud-Antwort einer Anlage mit Funk-Raumgeräten sind
sie noch nicht geprüft.

Vor 0.9.0 wurden solche Zeilen allein an ihrer Vorkommens-ID erkannt, und jede
Zeile, die nicht als `inactive` markiert war, wurde als Störung gelesen. Ein von
einer Version vor 0.9.0 gespeicherter Gerätefehler, der noch aktiv ist, behält
seine gespeicherte Identität und seine Zeit der ersten Beobachtung, bis er
endet; er wird also nicht erneut gemeldet, und eine entfernte Benachrichtigung
bleibt entfernt; nur sein Name wird korrigiert. Ein gespeicherter Ventilstatus
oder eine andere Zeile, die keine Störung mehr ist, endet nach zwei
vollständigen Abfragen mit einem normalen `resolved`-Ereignis. Teilten sich zwei
Geräte einen gespeicherten Vorfall, bleibt er bei einem von ihnen, und der
Fehler des anderen Geräts wird einmal als neue Störung gemeldet.

Für Störungen werden keine WLAN-Listen, Netzwerkdaten, Seriennummern oder
Update-Protokolle gelesen. Die Diagnose zeigt den Zustand der lokalen Liste
unter `local_error_list` (`not_attached`, `success`, `partial`, `no_answer`,
`stale`, `restored`) und die Anzahl der von ihr gemeldeten Störungen unter
`local_faults`.

## Zeitverhalten und Zuverlässigkeit

PointT wird im Normalbetrieb alle fünf Minuten geprüft und jede Minute, solange
eine Störung aktiv ist (im Profil Cloud-schonend alle zwei Minuten). Dafür zählt
nur eine echte Störung (eine Störung, eine kritische oder eine unbekannte
Meldung); eine Wartungs-, Warn- oder Informationsmeldung allein behält die fünf
Minuten, sodass ein anhaltender Wartungshinweis die Störungsquellen nicht
wochenlang jede Minute liest. Eine neue Meldung wird einmal ausgegeben. Eine
bestehende Meldung muss in zwei aufeinanderfolgenden vollständigen,
erfolgreichen Abfragen fehlen, bevor `resolved` ausgegeben wird.

Eine manuelle Aktualisierung einer Entität in Home Assistant macht die
dynamischen Gruppen des Koordinators, einschließlich der Meldungen, sofort
fällig. Cloud-Backoff und der Schutz durch den Leistungsschalter haben weiterhin
Vorrang.

Vorübergehende Netzwerkfehler, Anfragelimits, nicht unterstützte optionale
Ressourcen, fehlerhafte einzelne Einträge und teilweise Stapelantworten heben
eine bestehende Störung nicht auf. Der normalisierte aktive Ausgangszustand wird
privat gespeichert, sodass ein Neustart von Home Assistant keine Ereignisse
wiederholt, die noch aktiv sind.

Der Ausgangszustand speichert außerdem Hashes der benötigten Quellpfade, sodass
ein Neustart keine nicht lesbare Quelle vergessen kann. Gerätekennungen und rohe
Quellpfade sind in diesen gespeicherten Belegen nicht enthalten. Eine
fehlgeschlagene oder fehlerhafte Abfrage der Meldungen startet die Bestätigung
mit zwei Abfragen neu; unabhängige Abfragen tun das nicht. Ohne gültigen
Ausgangszustand lässt eine nicht lesbare Antwort den Gesamtzustand nicht
verfügbar, statt zu melden, dass die Anlage in Ordnung ist.

Während eines kurzen Cloud-Ausfalls behalten die Störungsentitäten den letzten
Zustand, den eine vollständige Abfrage bestätigt hat, solange die Anfragen nur
keine Antwort bekommen (auch HTTP 408 oder 499, keine rechtzeitige Antwort, etwa
eine Gateway-Zeitüberschreitung): für 15 Minuten nach dieser Abfrage (3 Minuten
bei einer aktiven Störung, 6 im Profil Cloud-schonend), siehe [Gültigkeit von
Messwerten](reading-validity.de.md#anzeigewerte-aus-mehreren-messwerten). In
dieser Zeit wird nichts als behoben gemeldet und nichts Neues gemeldet. Der
erste Zyklus, der wieder antwortet, liest die Störungsquellen sofort, nach
seinen übrigen Messwerten. Eine ausdrückliche Antwort wie 403, ungültige
Einträge, eine abgelehnte Anmeldung oder eine gestoppte Cloud-Verbindung beenden
diesen Zustand sofort, und die Entitäten sind bis zur nächsten vollständigen
Abfrage nicht verfügbar.

Eine Gateway-Zeitüberschreitung (504) oder keine rechtzeitige Antwort (408, 499)
der Störungsquellen pausiert sie nur dann 15 Minuten, wenn andere Messwerte
desselben Zyklus geantwortet haben. Werden sie nach den übrigen Messwerten
gelesen und scheitern sie weiter mit irgendeinem Serverfehler (5xx) oder ohne
rechtzeitige Antwort (HTTP 408 oder 499), während diese geantwortet haben,
werden sie ebenfalls 15 Minuten pausiert, auch wenn mehrere Störungsquellen
zusammen scheitern. Eine Störungsquelle, deren einzelne Abfrage noch geantwortet
hat, behält ihr normales Intervall, und der Zyklus liest seine übrigen Messwerte
wie gewohnt.

Die Suche liest auch die Störungsquellen der gefundenen Komponenten (zum
Beispiel `/heatSources/hs1/activefailure`). Eine solche Quelle, deren Abfrage
keine Antwort bekam (ein Serverfehler, eine Zeitüberschreitung oder in der
Antwort ausgelassen), wird 15 Minuten später erneut gelesen, dann nach einer
weiteren Stunde und nach sechs weiteren Stunden und ab dann alle sechs Stunden,
bis sie antwortet oder die nächste Suche (ein Neustart, eine Firmware-Änderung
oder eine erneute Suche) sie selbst liest. Bis zur dritten dieser späteren
Abfragen beendet die lokale Fehlerliste eines iCom-Gateways eine Störung nicht
allein, da diese Quelle sie noch melden könnte. Ab der dritten späteren Abfrage
ohne Antwort entscheidet die lokale Liste wieder allein; die sechsstündlichen
Abfragen gehen weiter, halten aber das Ende einer Störung nie zurück. Eine
Quelle, die bei einer von ihnen antwortet, ist wieder beteiligt wie jede andere.
Ein Anfragelimit liest sie direkt nach seiner Pause, und eine
ausdrückliche Antwort wie 403 oder 404 behält die 24-Stunden-Pause. Die
`runtime` des Gateways in der Diagnose zeigt `fault_sources_waiting`,
`fault_sources_retry_in_seconds`, `fault_source_reads_without_answer` und
`fault_sources_counted_as_waiting`.

Von älteren Versionen gespeicherte Ausgangszustände haben keine Quellbelege.
Ihre bestehenden Störungen werden vorsichtshalber gehalten, bis sie erneut
beobachtet werden; danach gelten die normalen Prüfungen auf Behebung. Ein
erneuter Neustart umgeht diesen Schutz nicht. Eine solche Störung, die einen
ganzen Tag lang vollständiger Abfragen (mindestens 12) keine Quelle mehr meldet,
zum Beispiel eine, die behoben wurde, während Home Assistant aus war, nimmt dann
an der normalen Behebung mit zwei Abfragen teil und endet mit einem
`resolved`-Ereignis.

### Störungsquellen, die es nicht mehr gibt

Eine Quelle, die einmal gelesen wurde, bleibt erforderlich, sodass eine Quelle,
die nur eine Zeit lang scheitert, nie eine Störung beendet. Eine Quelle, die
endgültig weg ist, zum Beispiel die Fehlerliste eines Funk-Raumgeräts, das
entfernt oder ersetzt wurde, würde dann jede Störung am Enden hindern. Sie ist
nicht mehr erforderlich, wenn:

- sie mindestens 24 Stunden lang bei jeder Abfrage mit HTTP 404 antwortet (und
  mindestens zweimal; auch über Neustarts hinweg), oder
- eine Suche, in der jeder Pfad eine endgültige Antwort bekommen hat (die
  Ressource oder einen Client-Fehler wie 404), sie nicht mehr findet, weder als
  Ressource noch als Störungsquelle der gefundenen Komponenten.

Eine anhaltende Ablehnung (HTTP 403) der Störungsquelle einer Komponente, des
`activefailure` eines Wärmeerzeugers oder der Fehlerliste eines Geräts, zählt
wie 404: Eine Folge von 403- oder 404-Antworten über mindestens 24 Stunden (und
mindestens zwei Abfragen) setzt sie außer Dienst. Ein 403 der
anlageneigenen Liste (`/notifications`), eine 5xx-Antwort, eine
Zeitüberschreitung oder eine Suche, die vorzeitig oder mit einer solchen Antwort
endete, zählt nie. Jede erfolgreiche Abfrage der Quelle beendet eine Folge von
404-Antworten. Ist eine Quelle nicht mehr erforderlich, zeigt Home Assistant
einen Reparaturhinweis, und das Protokoll enthält eine Warnung. Störungen, die
nur diese Quelle gemeldet hat, enden dann nach den nächsten zwei vollständigen
Abfragen mit einem normalen `resolved`-Ereignis. Ist das Gerät noch eingebaut,
zählt seine Fehlerliste wieder, sobald die Anlage sie wieder meldet. Der Hinweis
lässt sich ignorieren und verschwindet nach dem nächsten Neustart. Die Diagnose
zeigt die Anzahlen unter `fault_sources` (`required`, `not_found`, `removed`,
`unverified_faults`).

PointT hat im geprüften Störungsfall der K40 keinen Zeitstempel des Geräts
geliefert. In diesem Fall bedeuten `first_seen` und `observed_at`, wann Home
Assistant die Meldung zuerst gesehen hat. Das Ereignis meldet `time_source:
home_assistant_observed` und erfindet keine Start- oder Endzeit des Geräts.

## Beispiele für Automationen

Ersetze die Beispiel-Entitäts-IDs durch die, die auf deiner Anlage angelegt
wurden.

### Bei jedem Übergang in eine Anlagenstörung benachrichtigen

```yaml
automation:
  - alias: "Heating system fault"
    triggers:
      - trigger: state
        entity_id: binary_sensor.heating_system_fault
        from: "off"
        to: "on"
    actions:
      - action: notify.notify
        data:
          title: "Heating system fault"
          message: >-
            {{ state_attr('binary_sensor.heating_system_fault', 'summary')
               or 'Open Home Assistant and the appliance display for details.' }}
```

### Auf jede neu beobachtete Meldung reagieren

```yaml
automation:
  - alias: "New heating notification"
    triggers:
      - trigger: state
        entity_id: event.heating_system_notifications
        # Not when the entity returns from unavailable or unknown, for example
        # after a restart: that shows the last event again, not a new one.
        not_from:
          - unavailable
          - unknown
    conditions:
      - condition: template
        value_template: >-
          {{ trigger.to_state.attributes.event_type == 'appeared' }}
    actions:
      - action: notify.notify
        data:
          title: "New heating notification"
          message: >-
            {{ trigger.to_state.attributes.summary }}
            {% if trigger.to_state.attributes.code %}
            (code {{ trigger.to_state.attributes.code }})
            {% endif %}
```

### Eine Wartungsmeldung aufs Handy schicken

Wartungsmeldungen (zum Beispiel eine numerische Klasse 17 bis 20, oder 18 und 20
bei einem Raumregler) schalten Anlagenstörung nicht ein. Um sie aufs Handy zu
bekommen, filtere die Ereignisse nach Schwere:

```yaml
automation:
  - alias: "Heating maintenance due"
    triggers:
      - trigger: state
        entity_id: event.heating_system_notifications
        not_from:
          - unavailable
          - unknown
    conditions:
      - condition: template
        value_template: >-
          {{ trigger.to_state.attributes.event_type == 'appeared'
             and trigger.to_state.attributes.severity == 'maintenance' }}
    actions:
      - action: notify.notify
        data:
          title: "Heating maintenance"
          message: >-
            {{ trigger.to_state.attributes.summary }}
            {% if trigger.to_state.attributes.code %}
            (code {{ trigger.to_state.attributes.code }})
            {% endif %}
```

## Nicht unterstützte Anlagen

Die Sammel-Entitäten bleiben nicht verfügbar, wenn das Gateway keine lesbare
Ressource für aktuelle Meldungen bereitstellt. Andere Heizungsentitäten
funktionieren weiter. Optionale Ressourcen, die nie erfolgreich gelesen wurden
und HTTP 403 oder 404 liefern, werden übersprungen und erst nach ihrer
24-stündigen Pause für Fähigkeiten oder einer erneuten Suche wieder versucht.
Früher gefundene Ressourcen für aktuelle Meldungen, die 404 liefern, bleiben für
ihre nächste reguläre Abfrage vorgesehen und erholen sich mit einer gültigen
Abfrage; siehe [Störungsquellen, die es nicht mehr
gibt](#störungsquellen-die-es-nicht-mehr-gibt). Listen vergangener Störungen
werden beim Start auf ihre Verfügbarkeit geprüft, aber nicht wiederholt
abgefragt, weil derzeit keine Verlaufs-Entität sie verwendet.

Bekannte Zusammenfassungen von Codes sind kurz und eigenständig formuliert: für
geprüfte Fälle und für Codes, deren Bedeutung dokumentiert ist (kein Wortlaut
des Herstellers). Unbekannte Codes bleiben sichtbar, ohne erfundene Deutung. Für
ausführliche Serviceinformationen verwende das Display des Geräts und die
offizielle
[Bosch-Fehlercode-Suche](https://www.bosch-homecomfort.com/de/de/wohngebaeude/service-und-support/bosch-fehlercode-suche/).

> Home Assistant ersetzt keinen qualifizierten Fachbetrieb und keine Diagnose
> durch den Hersteller. Trenne oder verändere Heizungsanlagen nicht, nur um eine
> Teststörung zu erzeugen.
