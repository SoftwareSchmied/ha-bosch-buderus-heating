# Urlaubszeiten

Ich unterstütze auch [ältere ICOM- und WDDW2-Formate](legacy-holidays.md). ICOM
verwendet Plätze für ganze Tage ohne Uhrzeiten und ohne eigene Namen. WDDW2
bietet einen einzigen Ein/Aus-Modus ohne Kalenderdaten. Die Hinweise zu
Uhrzeiten und Namen unten beschreiben das moderne Urlaubsformat.

Öffne in der Integration den Dialog **Konfigurieren → Urlaubszeiten verwalten**,
um einen Urlaub anzulegen, zu bearbeiten oder zu löschen. Neue Daten bleiben
leer, Uhrzeiten stehen anfangs auf 08:00, und gespeicherte Zeiträume behalten
ihre tatsächlichen Zeiten. Das Öffnen dieser Dialoge verwendet die
zwischengespeicherten Daten der Integration und stellt keine zusätzlichen
PointT-Anfragen. Die Einstellungen der Benachrichtigungen bleiben über den
Konfigurationsdialog der Integration erreichbar.

Anlegen und Bearbeiten verwenden dasselbe Formular, mit den unterstützten
Einstellungen zusammen. Das Formular speichert direkt, ohne zusätzliches
Aktionsmenü. Bei einem vorhandenen Urlaub öffnet die rote Schaltfläche
**Urlaubszeit vollständig löschen** unten im Formular eine Bestätigung mit dem
gespeicherten Namen und den gespeicherten Daten. Das Öffnen der Bestätigung
speichert den aktuellen Entwurf nicht. Bleibt der Bestätigungsschalter aus,
kehrst du zum Bearbeiten zurück, und nicht gespeicherte Eingaben bleiben
erhalten. Das Löschen erfordert eine ausdrückliche Bestätigung.

Die Auswahl eines vorhandenen Urlaubs öffnet direkt das Bearbeitungsformular. Es
zeigt den gespeicherten Namen und die gespeicherten Daten zusammen mit den
unterstützten Einstellungen für Heizung, Warmwasser, Lüftung, Temperatur und
Kreise. Ein Namensfeld erscheint nur, wenn die Anlage das Speichern von Namen
unterstützt.

Der Kalender **Urlaubszeiten** bleibt ein zusätzlicher Weg, Zeiträume anzulegen,
ihre Namen und Daten zu ändern oder sie zu löschen. Sein Standard-Editor enthält
keine anlagenspezifischen Heizungseinstellungen.

Meldet das Gateway, wie viele Urlaube es speichert (bei einer K30/K40: die
Urlaube, die seine `activeModes` nennen können, `hm1` bis `hmN`), sagt die
Urlaubsliste das: „Du kannst bis zu N verschiedene Zeiträume anlegen.“ (bei
einem Platz: „Du kannst nur einen Zeitraum anlegen.“). Jeder Eintrag der Liste
belegt einen Platz, auch einer, der sich nicht lesen lässt. Sind alle Plätze
belegt, erklärt **Neue Urlaubszeit** die Grenze, statt das Formular zu öffnen,
und ein neuer Urlaub aus dem Dialog oder dem Kalender wird mit einer Meldung
abgelehnt, bevor etwas gesendet wird. Ohne eine eindeutig gemeldete Anzahl wird
nichts abgelehnt, und das Gateway entscheidet wie bisher.

Urlaubsfunktionen erscheinen nur, wenn das verbundene Gateway die nötigen
PointT-Ressourcen bereitstellt. Die verfügbaren Einstellungen können sich von
Anlage zu Anlage unterscheiden; die Integration zeigt nur Optionen an, die die
aktuelle Anlage anbietet.

Urlaubszeiten verwenden die Zeitzone der Anlage. Fehlt eine gültige Angabe, gilt
die in Home Assistant eingestellte Zeitzone. Eine Zeitzone für einen einzelnen
Zeitraum hat für diesen Vorrang. Kalender und Urlaubssensoren verwenden
dieselben Regeln und berücksichtigen dabei auch die Sommerzeit. Benannte
Zeitzonen werden asynchron vorbereitet, wenn sich die Daten der Ressourcen
ändern, ohne zusätzliche Cloud-Abfragen.

Urlaube liegen zwischen 2000 und 2100. Einen Urlaub mit einem Tag außerhalb
dieser Jahre lehnen Dialog und Kalender mit eigener Meldung ab, bevor etwas
gesendet wird, denn er ließe sich nicht zurücklesen. Ein gespeicherter Urlaub
außerhalb dieser Jahre, etwa mit dem offenen Ende 9999-12-31, gilt als nicht
lesbar; die übrigen Urlaube der Liste bleiben. Ein Datum mit einstelligem
Monat oder Tag (etwa `2026-1-5`) wird wie seine zweistellige Form gelesen,
auch mit Uhrzeit oder 24:00; geschrieben wird ein Datum immer zweistellig.

## Eine Urlaubszeit anlegen

Um vor dem Anlegen anlagenspezifische Betriebsarten zu wählen, öffne in der
Integration den Dialog **Konfigurieren → Urlaubszeiten verwalten** und wähle
**Neue Urlaubszeit**. Gib Name, Daten, angebotene Betriebsarten und Kreise im
selben Formular ein und wähle dann die Schaltfläche zum Absenden des Formulars.
Können mehrere Gateways Urlaube anlegen, wähle zuerst die Anlage. Die Option
**Neue Urlaubszeit** folgt der Sprache deines Profils, unabhängig von der
Sprache des Servers. Ein Gateway, das nur Daten kennt, verwendet Datumsfelder.
Dort ist das Ende der letzte Tag des Urlaubs, und ein Urlaub von einem Tag hat
denselben Beginn und dasselbe Ende; der Kalender behält sein ausschließliches
Ende. Das Feld des letzten Tages bietet die Tage ab dem ersten Tag an und zeigt
darunter die Dauer des Urlaubs und den Tag, an dem der Normalbetrieb
zurückkehrt, zum Beispiel „Urlaubsdauer: 3 Tage“ und „Normalbetrieb ab:
Montag, 4. November 2030“. Mit Uhrzeiten zeigt das Feld des Endes, wann der
Normalbetrieb zurückkehrt: zum Ende selbst. Diese Zeilen folgen der Sprache
deines Profils und ändern sich, während du die Daten wählst; die Daten, die du
speicherst, bleiben wie eingegeben.

Beide Daten sind anfangs leer. Wähle sie ausdrücklich; das vermeidet ungültige
automatische Datumswerte in betroffenen Home-Assistant-Oberflächen. Bei Anlagen,
die Uhrzeiten unterstützen, stehen getrennte Uhrzeiten für Beginn und Ende
anfangs auf **08:00** in der Zeitzone der Anlage. Beide lassen sich ändern, auch
auf **00:00**. Beim Bearbeiten eines vorhandenen Urlaubs werden seine
gespeicherten Stunden und Minuten angezeigt. Datums- und Uhrzeiteingaben stehen
direkt nebeneinander, auch auf schmalen Bildschirmen. Ein kleines
Oberflächenmodul zeigt diese nativen Browser-Eingaben und die
Löschen-Schaltfläche im vorhandenen Dialog der Integration an. Beide Formulare
lassen die Sekunden weg; für eingegebene Zeiten werden sie als 00 gesendet.
Zeiten verwenden 15-Minuten-Schritte: Die Minuten müssen 00, 15, 30 oder 45
sein. Die Zeitauswahl des Browsers bietet Viertelstunden an; eine von Hand
eingetippte Zeit, zum Beispiel 22:38, wird mit einer Meldung am betroffenen Feld
abgelehnt; wähle selbst eine passende Viertelstunde. Es wird nicht automatisch
gerundet. Muss eine Eingabe korrigiert werden, behält der Dialog den Namen und
die Daten, die du eingegeben hast. Mit Uhrzeiten zeigt ein Ende vor oder gleich
dem Beginn einen eigenen Fehler am Feld des Endes. Bei einem Gateway, das nur
Daten kennt, gilt das nur für ein Ende vor dem Beginn: Ein Ende am Tag des
Beginns ist ein Urlaub von einem Tag. Vorhandene Zeitstempel mit abweichenden
Sekunden bleiben unverändert, wenn nur Heizungseinstellungen bearbeitet werden.
Auch der Kalender meldet die Viertelstunden-Vorgabe, bevor er etwas schreibt.

Ortszeiten, die bei einer Zeitumstellung nicht existieren oder doppelt
vorkommen, werden abgelehnt, bevor eine Anfrage gesendet wird. Wähle eine Zeit
außerhalb des betroffenen Abschnitts. PointT-Urlaubsdaten tragen keinen
UTC-Versatz, daher kann auch ein Kalendertermin mit Versatz die beiden Vorkommen
einer doppelten Zeit nicht unterscheiden. Zeiträume können trotzdem über eine
Zeitumstellung reichen, wenn ihre Beginn- und Endzeiten eindeutig sind.

Der Standard-Kalenderdialog unterstützt das Anlegen weiterhin, wenn die üblichen
Vorgaben für dieses Gateway gültig sind. Er setzt nie eine nicht angebotene
Betriebsart ein. Verwende **Konfigurieren → Urlaubszeiten verwalten → Neue
Urlaubszeit**, wenn die Vorgaben nicht zu deiner Anlage passen.


1. Öffne den Kalender in Home Assistant.
2. Achte darauf, dass **Urlaubszeiten** in der Kalenderliste ausgewählt ist.
3. Wähle die Schaltfläche zum Hinzufügen eines Termins oder klicke im Kalender
   auf den gewünschten Tag oder die gewünschte Uhrzeit.
4. Wähle im Feld für den Kalender **Urlaubszeiten**, falls Home Assistant es
   nicht automatisch ausgefüllt hat.
5. Gib einen Titel ein und wähle Beginn und Ende.
6. Lass die Wiederholung auf „keine Wiederholung“ stehen. Lass Ort und
   Beschreibung leer, weil PointT diese Felder nicht unterstützt.
7. Wähle Speichern.

Die Integration sendet den neuen Zeitraum einmal und liest ihn aus PointT
zurück. Home Assistant meldet erst dann Erfolg, wenn die Heizungsanlage ihn
bestätigt hat.

Ein neuer Zeitraum des modernen Formats verwendet anfangs vorsichtige Vorgaben
(ein ICOM-Platz hat eigene, siehe [ICOM: Tage, Speicherplätze und
Einstellungen](legacy-holidays.md#icom-tage-speicherplätze-und-einstellungen)): alle angebotenen
Kreise, Heizen mit konstanter Temperatur, falls unterstützt, Warmwasser aus,
Lüftung aus, falls unterstützt, und thermische Desinfektion an, falls
unterstützt. Die konstante Temperatur ist diejenige, die die
Urlaubskonfiguration des Gateways meldet, wenn sie innerhalb der gemeldeten
Grenzen liegt (eine K40 meldet 18 °C), sonst 17 °C. Prüfe diese Einstellungen
wie unten beschrieben.

## Heizung, Warmwasser und Lüftung einstellen

1. Öffne **Einstellungen → Geräte & Dienste → Integrationen**.
2. Suche **Bosch/Buderus Home Comfort**. Gibt es mehrere Einträge, verwende den
   für das Gateway, zu dem der Urlaub gehört.
3. Wähle **Konfigurieren** am Eintrag der Integration.
4. Wähle **Urlaubszeiten verwalten**.
5. Wähle die Urlaubszeit, um ihre Einstellungen zu öffnen.
6. Passe die Einstellungen an, die die Anlage anbietet:

   | Einstellung | Bedeutung |
   |---|---|
   | Anwenden auf | Heiz-, Warmwasser- oder Lüftungskreise, die diesem Urlaub zugeordnet sind |
   | Heizung | Wie Samstag, Konstante Temperatur, Aus oder Absenken |
   | Konstante Temperatur | Raum-Sollwert, der nur mit Konstante Temperatur verwendet wird; der Bereich, den dieses Gateway anbietet |
   | Warmwasser | Wie Samstag, Aus, Eco+, Eco, Komfort oder Aus bei thermischer Desinfektion |
   | Lüftung | Wie Samstag, Aus, Lüfterstufe 1–4 oder Bedarf |
   | Thermische Desinfektion | Ob die thermische Desinfektion während des Urlaubs eingeschaltet bleibt |

7. Wähle die Schaltfläche zum Absenden des Formulars.

Die Integration schreibt die Konfiguration einmal und liest jedes Feld zurück.
Die Erfolgsmeldung bedeutet, dass PointT die gewünschten Einstellungen
zurückgegeben hat, nicht nur, dass es die Anfrage angenommen hat.

## Datum, Uhrzeit oder Name ändern

1. Öffne in der Integration den Dialog **Konfigurieren → Urlaubszeiten
   verwalten**.
2. Wähle den Urlaub, um seine Details direkt zu öffnen.
3. Ändere den vorausgefüllten Namen, Beginn oder das Ende. Heizungseinstellungen
   lassen sich im selben Formular anpassen. Der Name ist optional: Lass ihn leer
   oder lösche ihn, um den Standardnamen der Heizungsanlage zu speichern
   (erwartet, nicht getestet). Ein leerer Name geht als leerer Text hinaus,
   wo das Gateway ein Namensformat meldet, sonst als null.
4. Wähle die Schaltfläche zum Absenden des Formulars. Muss eine Eingabe
   korrigiert werden, bleiben die eingegebenen Werte im Formular. Zeiten
   verwenden Viertelstunden-Schritte, ohne automatisches Runden.

Ein Urlaub, der ohne konstante Temperatur gespeichert ist, bleibt änderbar:
Die konstante Temperatur bleibt aus der Änderung heraus, solange du keine
einträgst. Eine leere Heiz- oder Warmwasser-Betriebsart eines gespeicherten
Urlaubs gilt als keine und bleibt ebenfalls aus der Änderung heraus; die
Betriebsart, die das Gateway dann behält, wird angenommen.

Mit Uhrzeiten ist das Ende ausschließlich. Ein ganztägiger Urlaub vom 1. bis
einschließlich 8. August endet zum Beispiel am 9. August um 00:00. Bei einem
Gateway, das nur Daten kennt, ist das Ende der letzte Tag des Urlaubs, der 8.
August; die Urlaubsliste nennt ganze Tage vom ersten bis zum letzten Tag. Bei
Anlagen, die Uhrzeiten unterstützen, wird der 29. Oktober um 00:00 als 29.
Oktober um 00:00 gesendet, ohne Umrechnung auf den Vortag um 24:00 und ohne
Runden auf 23:45. Vorhandene Antworten mit 24:00 werden weiterhin als der
gleichwertige Folgetag um 00:00 gelesen.

Du kannst auch den Termin im Kalender **Urlaubszeiten** öffnen, Bearbeiten
wählen und Titel, Beginn oder Ende ändern. Kalenderansichten mit Drag-and-drop
können ihn auch verschieben oder in der Länge ändern. Lass die Wiederholung auf
„keine Wiederholung“ stehen.

Eine Änderung nur der Kalenderdetails erhält die zugeordneten Kreise, die
Betriebsarten für Heizung, Warmwasser und Lüftung, die Einstellung der
thermischen Desinfektion und die konstante Temperatur. Home Assistant kann einer
gewöhnlichen Bearbeitung eine technische Termin-Kennung anhängen; die
Integration verarbeitet diese Kennung, ohne den Termin als wiederkehrend zu
behandeln.

Vor dem Anlegen oder Bearbeiten liest die Integration eine vollständige aktuelle
Urlaubsliste. Bearbeitungen führen nur die in Home Assistant geänderten Felder
mit diesem aktuellen Zeitraum zusammen und erhalten so Änderungen, die in der
Hersteller-App gemacht wurden. Widersprüchliche Änderungen desselben Felds
stoppen das Schreiben; öffne den Termin erneut und prüfe seine aktuellen
Einstellungen, bevor du ihn noch einmal absendest. Lesen und Schreiben sind
getrennte Anfragen, daher lässt sich eine Änderung von außen in diesem kurzen
Abstand nicht atomar ausschließen.

Gibt PointT nach dem Schreiben andere Einstellungen zurück, zeigt die
Integration sofort diesen tatsächlichen Urlaub an. Der Dialog zeigt den
gewünschten und den zurückgegebenen Zeitraum und bittet dich, den vorhandenen
Eintrag zu bearbeiten. Eine HTTP-Bestätigung allein beweist nicht, dass jeder
gewünschte Wert gespeichert wurde.

Das Anlegen wird verhindert, wenn die aktuelle Liste bereits einen Urlaub mit
demselben Beginn und derselben Kreisauswahl enthält, auch einen Eintrag mit
geändertem Ende. Bleibt das Anlegen unbestätigt, schließt sich der Dialog, statt
dasselbe Formular erneut zum Absenden anzubieten. In den nächsten zehn Minuten
prüft ein weiterer Versuch, für dasselbe Gateway einen Urlaub anzulegen, nur die
ungeklärte Anfrage; danach endet die Sperre, sobald eine vollständige aktuelle
Liste keinen Eintrag zeigt, den die Anfrage angelegt haben könnte. Das gilt
auch beim Wechsel zwischen dem Optionsdialog und dem Kalender. Andere Gateways
sind nicht betroffen. Die Sperre für ungeklärte Anfragen liegt nur im
Speicher, nach einem Neuladen oder Neustart bleibt also nur die Prüfung auf
Duplikate in der aktuellen Liste. Prüfe die Hersteller-App, bevor du eine
Anfrage wiederholst, deren Ergebnis unbekannt ist.

## Eine Urlaubszeit löschen

1. Öffne **Konfigurieren → Urlaubszeiten verwalten** und wähle den Urlaub.
2. Drücke **Urlaubszeit vollständig löschen** unten im Bearbeitungsformular. Das
   öffnet die Bestätigung, ohne vorher Änderungen im Formular zu speichern, auch
   unvollständige oder ungültige Datumsänderungen.
3. Prüfe in der Bestätigung den gespeicherten Namen und die gespeicherten Daten.
   Bei mehreren Gateways wird auch die Anlage angezeigt.
4. Wähle **Diese Urlaubszeit vollständig löschen** und sende ab. Bleibt der
   Bestätigungsschalter aus, kehrst du direkt zum Bearbeiten zurück, und nicht
   gespeicherte Eingaben bleiben erhalten.

Das Löschen entfernt den Zeitraum aus der Heizungsanlage und dem Kalender. Die
Integration liest vor dem Löschen die aktuelle Urlaubsliste und lehnt die
Anfrage ab, wenn sich der gewählte Zeitraum geändert hat, seit die Bestätigung
angezeigt wurde. Das bedeutet beim Löschen über den Optionsdialog ein
zusätzliches Lesen der Liste; das Öffnen der Menüs oder Formulare stellt keine
zusätzlichen Cloud-Anfragen. Eine Änderung von außen zwischen diesem Lesen und
dem Löschen lässt sich nicht atomar ausschließen.

Du kannst auch den Termin im Kalender **Urlaubszeiten** öffnen, das Löschen des
Termins wählen und bestätigen.

Auch das Löschen wird bestätigt, indem die Urlaubsliste aus PointT zurückgelesen
wird.

## Grenzen und Fehlersuche

- Wiederkehrende Termine werden nicht unterstützt. Eine echte Wiederholungsregel
  oder der Bereich „dieser und alle folgenden Termine“ wird abgelehnt, ohne
  etwas zu schreiben.
- Ein einzelner nicht lesbarer Eintrag in der Urlaubsliste blockiert nicht
  das Anlegen, Bearbeiten oder Löschen der übrigen Urlaube. Ein solcher Eintrag
  bleibt, wie er ist: Er wird im Kalender nicht angezeigt und lässt sich in Home
  Assistant nicht bearbeiten. Ein Löschen gilt erst als bestätigt, wenn sein
  Eintrag verschwunden ist, auch als nicht lesbarer. Ein Eintrag ohne eigene ID
  oder eine doppelt aufgeführte ID blockiert alle Änderungen.
- Ort und Beschreibung speichert PointT nicht.
- Während ein Urlaub oder eine Extra-Warmwasserladung aktiv ist, bleiben die
  Bedienelemente der Heizkreise und des Warmwassers nutzbar, und eine Änderung
  wird wie sonst gesendet; das Gerät kann sie erst nach dem Ende des Urlaubs
  übernehmen. Der Binärsensor **Urlaubsmodus aktiv** zeigt, ob ein Urlaub
  läuft.
- Ein Kalendertermin mit Uhrzeiten bei einem Gateway, das nur ganze Tage
  speichert, und ein geänderter Titel bei einem Gateway, das keinen Urlaubsnamen
  speichert, werden mit eigener Meldung abgelehnt, bevor etwas gesendet wird.
- Ist **Urlaubszeiten** schreibgeschützt oder **Urlaubszeiten verwalten** nicht
  verfügbar, hat das Gateway keine aktuelle, vollständige Schreibkonfiguration
  geliefert. Bietet die Konfiguration genau einen der Datumsmodi `date` und
  `dateTime` an, gilt dieser Modus. Sonst zeigt der erste Urlaub der Liste das
  Format: Ein Beginn mit einem Datum allein (`2030-08-01`) bedeutet ganze Tage,
  alles andere Datum und Uhrzeit; ohne Urlaub gelten Datum und Uhrzeit im
  15-Minuten-Raster (erwartet, nicht getestet). Eine nicht lesbare Option einer
  Modusliste lässt die übrigen Optionen bestehen; eine Konfiguration ohne Kreis
  oder mit ungültigen Temperaturgrenzen hält den Kalender weiterhin
  schreibgeschützt. Bietet das Gateway für seine Zeiträume keine Kreise an,
  ergänzt die Integration keine Betriebsarten oder Kreise, die das Gateway nicht
  gemeldet hat; die Zeiträume bleiben dann schreibgeschützt und lassen sich in
  der App ändern. Lade die Integration neu und versuche es noch einmal; nicht
  unterstützte Anlagen bleiben sicher schreibgeschützt.
- Während eines kurzen Cloud-Ausfalls zeigt der Kalender die letzten Zeiträume
  innerhalb ihrer Gültigkeit weiter an, bietet aber keine Änderungen an. Eine in
  dieser Zeit versuchte Änderung beantwortet Home Assistant selbst als nicht
  unterstützt, nicht mit einer Meldung zum Ausfall. Es wird nichts gesendet;
  versuche es erneut, sobald die Cloud antwortet.
- Änderungen in der App, während der Konfigurationsdialog offen ist, bleiben für
  Felder erhalten, die du nicht bearbeitet hast. Widersprüchliche Änderungen
  desselben Felds werden abgelehnt; öffne den Dialog erneut, um die aktuellen
  Werte zu prüfen.
- Ein fehlgeschlagenes oder unbestätigtes Schreiben wird nie automatisch
  wiederholt. Prüfe die Cloud-Verbindung und sende die Änderung erst erneut,
  nachdem du den aktuellen Zeitraum geprüft hast.
