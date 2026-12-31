# Quellenauswahl für gepaarte Messwerte

Ein vorhandener Sensor oder binärer Sensor eines gepaarten Messwerts kann von
der lokalen oder der Cloud-Verbindung versorgt werden. Gepaarte Messwerte
verwenden auf beiden Schnittstellen denselben dokumentierten Pfad, sind keine
Zähler und lassen sich nicht über die Cloud einstellen.

- **Mit laufender Cloud:** Die Option **Lokale Werte für vorhandene Entitäten**
  entscheidet: Ist sie eingeschaltet, wird der lokale Wert angezeigt; ist sie
  ausgeschaltet, der Cloud-Wert. Die Option ist standardmäßig eingeschaltet,
  wenn eine Anlage ihren ersten lokalen Zugang bekommt und wenn eine nur mit
  lokalem Zugang eingerichtete Anlage zur Cloud hinzukommt; eine zuvor
  gespeicherte Wahl bleibt. Bei einer Anlage mit iCom-Zugang ist sie
  eingeschaltet, solange keine Wahl gespeichert ist, auch bei einem Zugang, der
  mit einer früheren Version eingerichtet wurde.
- **Ohne Cloud:** Ist die Cloud ausgeschaltet, braucht sie eine neue Anmeldung,
  ist sie pausiert, durch ein Anfragelimit gebremst oder nicht erreichbar,
  zeigen gepaarte Messwerte immer ihre lokalen Werte, unabhängig davon, ob die
  Option ein- oder ausgeschaltet ist. Zähler folgen derselben Regel unter der
  Zählerregel unten, sodass sie nie rückwärts zählen.

Die Regeln unten beschreiben die Auswahl, wann immer lokale Werte verwendet
werden.

## Regeln

- **Lokal zuerst.** Ein aktueller lokaler Messwert wird angezeigt. Sonst wird
  der Cloud-Messwert innerhalb seiner
  [Gültigkeitsgrenze](reading-validity.de.md) angezeigt; sonst ist die Entität
  nicht verfügbar.
- **Lokal nie seltener abgefragt.** Mit eingeschalteter Option werden gepaarte
  Messwerte lokal mit min(lokales Intervall, Cloud-Intervall) abgefragt, nie
  unter 60 Sekunden, sodass der lokale Wert mindestens so aktuell ist, wie es
  die Cloud wäre. Keine Obergrenze gibt es für Messwerte, die die Cloud nur
  einmal liest, für einstellbare Messwerte, für Messwerte, die die Cloud nicht
  liefert, und solange die Cloud-Verbindung nicht läuft. Bis eine laufende Cloud
  ihre Messwerte gefunden hat, gilt ihr kürzestes Intervall. Eine geänderte
  Obergrenze lässt einen Messwert nie schneller altern als das Intervall, das
  bei seiner letzten Abfrage geplant war.
- **Wegschalten:** Das geschieht, wenn der lokale Messwert abläuft (drei
  verpasste Intervalle) oder eine ausdrückliche lokale Antwort ihn beendet. Es
  gibt keinen zusätzlichen Fehlerzähler. Eine Pause des lokalen Zugangs (zum
  Beispiel nach einer fehlgeschlagenen Anfrage) behält die lokalen Messwerte,
  bis sie ablaufen; ein abgelehntes Token, ein geändertes Zertifikat oder ein
  nicht verfügbarer Zugang beenden sie sofort.
- **Zurückschalten:** Das geschieht mit dem ersten gültigen lokalen Messwert.
  Die Grenze von drei Intervallen beschränkt das Umschalten auf höchstens einen
  Wechsel hin und zurück je drei Intervalle.
- **Listen:** Wärmeanforderung und Unterstützungsstatus des variablen Tarifs
  werden lokal angezeigt, wenn jeder Eintrag einer ist, den die Cloud angibt
  (oder, wenn sie keine angibt, die lokale Antwort); eine leere Liste zeigt
  denselben Zustand wie eine leere Cloud-Liste. Sonst bleibt die Cloud-Liste,
  und die Diagnose nennt den Grund (`unknown_entry` oder `shape_differs` für
  eine andere Form).
- **Texte:** Sie folgen derselben Regel: Gibt die Cloud die Werte eines
  Text-Messwerts an, behält ein lokaler Text, den sie nicht angibt, den
  Cloud-Zustand (`unknown_entry`), sodass ein gültiger Zustand nie zu einem
  unbekannten wird.
- **Widersprüchliche gültige Messwerte:** Angezeigt wird der lokale Wert. Die
  Diagnose zählt abweichende Paare; eine automatische Reaktion gibt es nicht.
- Die Auswahl einer Quelle startet keine Anfrage, schaltet nie eine
  ausgeschaltete Verbindung ein und ändert nie, wohin geschrieben wird:
  Geschrieben wird über die Cloud, außer bei einem iCom-Gateway (siehe
  [Schreiben](#schreiben)).

## Cloud-Abfragen, während lokale Werte angezeigt werden

Solange **Lokale Werte für vorhandene Entitäten** eingeschaltet ist und eine
Entität den lokalen Wert eines gepaarten Messwerts zeigt, liest die Cloud diesen
Messwert nur alle 15 Minuten statt jede Minute oder alle fünf Minuten. Im Profil
Cloud-schonend wird ein Messwert der Zwei-Minuten-Gruppe alle 14 Minuten gelesen
(sieben ihrer Intervalle), einer der Fünf-Minuten-Gruppe alle 15 Minuten.
Messwerte aus Gruppen, die die Cloud alle zehn Minuten oder seltener liest,
behalten ihr Intervall.

- **Wechsel zum Cloud-Wert:** Ist der lokale Zugang nicht bereit oder
  fehlgeschlagen, ist der lokale Messwert abgelaufen oder passt er nicht, oder
  wird die Option ausgeschaltet, liest die Cloud den Wert sofort, wenn er älter
  als sein normales Intervall ist, und von da an in seinem normalen Takt. Bis
  diese Abfrage eintrifft, meist innerhalb von Sekunden, zeigt die Entität den
  letzten Cloud-Wert (siehe [Gültigkeit](reading-validity.de.md)). Ohne
  funktionierende Cloud liest ihn der nächste funktionierende Cloud-Zyklus
  zuerst.
- **Der lokale Zugang behält seinen Takt.** Das lokale Intervall eines gepaarten
  Messwerts folgt weiterhin dem normalen Cloud-Intervall, sodass der lokale Wert
  der aktuellere bleibt.
- **Unverändert:** Unverändert bleiben Zähler (ihre Cloud-Zählerstände
  entscheiden über Quellenwechsel), jede Einstellung, die sich über die Cloud
  ändern lässt, und Messwerte, deren Cloud-Wert ein Bedienelement oder eine
  berechnete Entität verwendet: der aktuelle Warmwasser-Sollwert (das Ziel der
  Warmwasserentität), die aktuelle Sommer-/Winter-Betriebsart eines Heizkreises
  (vor einer Heizungsänderung geprüft) und der Systemdruck (der berechnete
  Druckstatus).
- **Nach einem bestätigten Schreiben:** Die langsameren Messwerte desselben
  Kreises werden wie bisher mit dem nächsten regulären Cloud-Zyklus gelesen.
- Eine ausdrückliche Aktualisierung in Home Assistant liest jeden Messwert
  sofort.
- Die optionalen Entitäten „(Cloud)“ und der Diagnosevergleich von Cloud- und
  lokalen Messwerten zeigen für diese Messwerte Cloud-Werte, die bis zu 15
  Minuten alt sind; der Abstand der Empfangszeiten eines Paares wächst
  entsprechend.

## Zähler

Gepaarte Energie-, Start- und Laufzeitzähler folgen derselben Regel „lokal
zuerst“, mit einer Ergänzung: Ein Zähler wechselt seine Quelle nur, wenn jede
davon angezeigte Zahl mindestens so groß ist wie die zuletzt angezeigte. Das
umfasst jeden Teil (zum Beispiel Verdichter, Zuheizer und erzeugte Energie) und
die abgeleiteten Werte (Strom gesamt, Umweltenergie). Home Assistant würde einen
niedrigeren Zählerstand sonst als negativen Verbrauch aufzeichnen oder als
Zählerrücksetzung, die den ganzen Zählerstand noch einmal zur Statistik addiert.

- Ist die bevorzugte Quelle niedriger, bleibt die bisherige Quelle, solange ihr
  Messwert gültig ist; danach ist der Zähler nicht verfügbar, bis eine Quelle
  den letzten Zählerstand erreicht. Eine Lücke im Verlauf, nie ein künstlicher
  Verbrauch.
- Der Rückfall auf die Cloud, zum Beispiel wenn lokale Werte ausgeschaltet
  werden oder der lokale Messwert abläuft, folgt derselben Regel.
- Innerhalb einer Quelle wird ein kleiner Rückgang so angezeigt, wie er gemeldet
  wird, zum Beispiel die erzeugte Wärme während einer Abtauung. Ein Rückgang
  eines Teils um mehr als 10 % wird zurückgehalten, bis er 15 Minuten über
  mindestens drei Messwerte derselben Quelle angedauert hat: Kurze niedrige oder
  Null-Messwerte (ein Gateway, das nach einem Neustart zweimal hintereinander 0
  meldet) zählen nie den ganzen Zähler noch einmal, und eine echte Rücksetzung
  des Gerätezählers wird sichtbar, sobald sie bestätigt ist. Solange ein
  Rückgang zurückgehalten wird, zeigt der Zähler die andere Quelle, wenn sie
  nicht niedriger ist, sonst nichts.
- Die Teile müssen genau übereinstimmen. Einheiten müssen dieselbe Schreibweise
  haben, oder es stehen die bewährten einheitenlosen kWh der Cloud-Energiezähler
  den lokalen kWh gegenüber. Dasselbe gilt für die Betriebszeit eines
  Wärmeerzeugers (`/heatSources/{hs}/workingTime`): Ihr Cloud-Wert hat keine
  Einheit und zählt Sekunden, der lokale meldet `s`, sodass sie auch dem
  lokalen Zugang folgen kann. Andere Laufzeitzähler mit
  abweichenden Einheiten bleiben bei der Cloud.
- Ohne gespeicherten Verlauf, zum Beispiel nach dem Einschalten der Funktion
  oder bei einem nicht lesbaren Speicher, setzt die Cloud den ersten
  Zählerstand; ein lokaler Zählerstand wird erst danach verwendet. Eine nur mit
  dem lokalen Zugang eingerichtete Anlage hatte nie einen Cloud-Zählerstand:
  Dort beginnt ein Zähler, den die Cloud für die Anlage nie angeboten hat, mit
  seinem ersten lokalen Messwert, und ab dann gelten dieselben Regeln.
- Ein erster Zählerstand, dessen Teile alle 0 sind (zum Beispiel während eines
  Neustarts des Gateways gelesen), setzt aus beiden Quellen den ersten
  Zählerstand erst, wenn die Null 15 Minuten über mindestens drei
  Messwerte angedauert hat, wie eine Zählerrücksetzung. Bis dahin zeigt der
  Zähler keinen Wert, sodass ein echter Messwert nach einer vorübergehenden 0
  nie als Verbrauch gezählt wird.
- Ein Teil, der in einem Messwert fehlt, behält seine zuletzt angezeigte Zahl
  und bindet damit weiterhin einen späteren Quellenwechsel. Hört die angezeigte
  Quelle auf, ihn zu melden, wartet der Teil wie einer, der von der anderen
  Quelle übernommen wurde: Er bindet wieder, sobald er zurück ist. Sieben Tage
  nachdem die angezeigte Quelle aufgehört hat, ihn zu melden, wird er verworfen,
  sobald kein aktueller Messwert ihn meldet.
- Ist die Quelle, aus der ein Zähler zuletzt angezeigt wurde, endgültig weg (ihr
  Zugang entfernt oder ausgeschaltet), darf die andere Quelle übernehmen, sobald
  ihre Zahlen für die Teile, die beide melden, nicht niedriger sind. Ein
  gespeicherter Teil, den kein aktueller Messwert mehr meldet, wird sieben Tage
  nach dem Wechsel verworfen; ein Teil, der gemeldet wird, wartet, bis er seine
  Zahl erreicht. Eine angezeigte Zahl geht nie zurück.
- Die zuletzt angezeigten Zahlen und die Quelle werden in Home Assistant
  gespeichert, und ein Quellenwechsel wird sofort geschrieben. Nach einem
  Neustart kommt die zuletzt angezeigte Quelle zuerst. Andere Änderungen werden
  höchstens etwa eine Minute nach der ersten geschrieben, und spätere Änderungen
  schieben dieses Speichern nie auf; nur ein abrupter Stopp innerhalb dieser
  Minute kann einen älteren Zählerstand im Speicher lassen. Das Entfernen des
  Integrationseintrags entfernt die gespeicherten Zählerstände.
- Die Diagnose zeigt je Zähler-Messgröße die angezeigte Quelle, die Anzahl der
  Quellenwechsel und der verhinderten Wechsel sowie Belege für vergleichbare
  Zählerpaare: gleich oder verschieden, größte relative Abweichung in Prozent,
  feinster gemeldeter Schritt jeder Quelle und der Abstand der Empfangszeiten.
  Absolute Zählerstände sind nie enthalten.

## Schreiben

Bei einer Anlage mit lokalem K40/K40RF-Zugang werden Einstellungen nur über die
Cloud geschrieben, unter derselben Sperre wie das Abfragen, und nur das
Zurücklesen über die Cloud bestätigt ein Schreiben. Lokale Messwerte werden nie
verwendet, um ein solches Schreiben zu prüfen, vorzubereiten oder zu bestätigen,
und Bedienelemente wie Klima, Warmwasser, Zahl, Auswahl, Schalter und Zeit
zeigen weiterhin Cloud-Werte.

Ein iCom-Gateway ist die Ausnahme: Mit eingeschalteter Option **Lokale Werte für
vorhandene Entitäten** und bereitem lokalem Zugang, oder solange die Cloud
bekanntermaßen nicht verfügbar ist, geht eine Änderung zuerst über den lokalen
Zugang, und der Weg, der sie sendet, liest sie auch vorher und bestätigt sie
durch Zurücklesen; eine Anlage ohne Cloud-Konto schreibt nur über den lokalen
Zugang. Urlaubszeiten, Zeitprogramme, die Uhr des Gateways und der Urlaub eines
Heizkreises an einem CAN-Bus bleiben bei der Cloud. Siehe
[Schreiben](icom-local-access.de.md#schreiben).

Nach einem bestätigten Schreiben gewinnt ein lokaler Messwert desselben Kreises
(zum Beispiel jeder Messwert unter `/heatingCircuits/hc1` nach einer Änderung
seines manuellen Raum-Sollwerts), der vor der Bestätigung empfangen wurde, nicht
mehr gegen einen Cloud-Messwert, der danach empfangen wurde. Eine laufende
lokale Quelle wird einmal gebeten, die gepaarten Messwerte dieses Kreises erneut
zu lesen, innerhalb ihrer bestehenden Grenzen für ausdrückliche Abfragen, sodass
die Sensoren innerhalb von Sekunden wieder aktuell sind. Hat die geschriebene
Einstellung selbst einen lokalen Messwert, wird der erste lokale Messwert nach
der Bestätigung mit dem bestätigten Wert verglichen; die Diagnose zählt je
Messgröße übereinstimmende, abweichende, nicht vergleichbare und nicht geprüfte
(kein lokaler Messwert innerhalb von zehn Minuten) Rücklesungen. Eine Abweichung
wird nur gezählt: Der Befehl wird nie wiederholt. Die Regel gilt für
Einstellungen, die über die Bedienelemente geschrieben werden; Programm- und
Urlaubsänderungen lösen sie nicht aus, ihre Wirkung folgt den regulären
Abfragen.

## Messwerte und Bedienung

Messwerte und Bedienung bleiben getrennt. Sensoren zeigen während eines
Cloud-Ausfalls weiter Messwerte, aus der lokalen Verbindung oder innerhalb der
Cloud-Gültigkeitsgrenze. Bedienelemente wie Klima, Warmwasser, Zahl, Auswahl,
Schalter und Zeit sind ohne aktuellen Cloud-Zyklus nicht verfügbar, damit nichts
bedienbar aussieht, wenn kein Befehl gesendet werden kann. Nur ein Wert
innerhalb eines Bedienelements folgt dem Sensor: Die aktuelle
Warmwassertemperatur der Warmwasserentität verwendet denselben gepaarten lokalen
Messwert wie der Sensor der Warmwassertemperatur; ihre Betriebsart, ihr Sollwert
und Schreibvorgänge bleiben bei der Cloud.

Innerhalb einer Entität werden Quellen nie gemischt, aber getrennte Entitäten
zeigen jeweils ihren eigenen neuesten gültigen Messwert. Zusammengehörige Werte
aus verschiedenen Quellen können daher kurz nicht zusammenpassen: Zum Beispiel
zeigt die lokal jede Minute gelesene Verdichterleistung bereits 0 W, während ein
Betriebszustand, den die Cloud nur alle paar Minuten meldet, noch Heizen zeigt.
Beide stimmen für ihren eigenen Zeitpunkt; sie auf eine Quelle zu bündeln, würde
die schnelleren lokalen Messwerte aufgeben.

Lassen sich Einstellungen nicht ändern, nennt der Dialog „Anlage bedienen“ den
Grund, statt eine leere Liste zu zeigen: Eine Anmeldung ist nötig, der
Cloud-Zugang ist gestoppt, die Cloud ist nicht erreichbar, eine Pause nach einem
Anfragelimit oder nach wiederholten Fehlern (mit ihrem ungefähren Ende) oder
Werte, die noch nicht aktuell sind. Ohne Cloud-Zugang erklärt er, dass der
lokale Zugang nur liest. Die Diagnose-Entität „Cloud-Bedienung möglich“
(standardmäßig deaktiviert) zeigt denselben Zustand, mit dem Grund und dem Ende
einer Pause als Attribute, für Dashboards und Automationen. Sie deckt auch eine
Pause des ganzen Kontos nach einem Anfragelimit ab und bewertet sich neu, wenn
eine Pause endet. Solange der Cloud-Zugang eine neue Anmeldung braucht oder
gestoppt ist, werden die Cloud-Quelle und ihre Entitäten, auch diese, nicht
bereitgestellt; der Dialog nennt dann den Grund.

## Entitäten je Quelle und die angezeigte Quelle

Jeder Messwert behält genau eine reguläre Entität. Mit eingeschaltetem lokalem
Zugang bekommt jeder einfache gepaarte Sensor-Messwert, der kein Zähler ist,
außerdem zwei Diagnose-Entitäten, „… (lokal)“ und „… (Cloud)“, standardmäßig
deaktiviert. Sie zeigen jeweils eine Quelle allein, unabhängig von der Option
für lokale Werte, zur Fehlersuche und für Vergleichsgrafiken; eine Einstellung,
die sich über die Cloud ändern lässt, kann in „(lokal)“ als lokal gelesen
erscheinen, und dort wird nichts geschrieben. Sie haben keine Zustandsklasse,
erzeugen also nie eine zweite Langzeitstatistik oder Energiereihe neben der
regulären Entität. Zähler, berechnete Werte und Messwerte, die in mehrere Teile
aufgeteilt sind, bekommen keine; boolesche Messwerte haben noch keinen
vergleichbaren lokalen Wert. Wird der lokale Zugang entfernt oder ausgeschaltet,
werden die beiden Entitäten nicht mehr bereitgestellt und lassen sich in Home
Assistant löschen. Das Entfernen des lokalen Zugangs löscht oder verschiebt nie
reguläre Entitäten oder das Gerät. Wird dasselbe Gateway erneut hinzugefügt,
verwendet es dieselben Identitäten, sodass Namen und Aktivierungsentscheidungen
der Entitäten je Quelle erhalten bleiben.

Gepaarte reguläre Sensoren mit eingeschaltetem lokalem Zugang tragen das
Attribut `source` (`local` oder `cloud`) für den Wert, den sie zeigen. Ein
Wechsel der Quelle wird im Verlauf aufgezeichnet wie jede Änderung eines
Attributs.

## Deaktivieren, ausblenden oder ausschalten

- Das Deaktivieren einer Entität entfernt ihren Zustand und ihre Aufzeichnung;
  das Abfragen geht weiter, weil andere Entitäten und der Vergleich die Daten
  noch verwenden.
- Das Ausblenden einer Entität hält sie nur aus automatischen Dashboards heraus;
  ihr Zustand und ihre Aufzeichnung gehen weiter.
- Das Ausschalten eines Zugangs in den Verbindungseinstellungen stoppt seine
  Anfragen.
- Das Deaktivieren des Geräts der Anlage in Home Assistant deaktiviert alle
  seine Entitäten; die Zugänge laufen weiter. Um die Anfragen zu stoppen,
  schalte die Zugänge aus; um alles zu stoppen, deaktiviere den ganzen
  Integrationseintrag.

Der lokale Zugang fragt weiter ab, solange die Option für lokale Werte
ausgeschaltet ist, sodass der Vergleich und die Diagnose aktuell bleiben und das
Einschalten der Option sofort wirkt. Aktivierungsentscheidungen bleiben
erhalten: Die Integration aktiviert nur Entitäten wieder, die sie selbst
deaktiviert hat, und aktiviert nie die Entitäten je Quelle.

## Wenn die Cloud stoppt

Einen kurzen Überblick über beide Zugänge und den Betrieb ohne Cloud gibt es
unter [Cloud- und lokaler Zugang](operation-without-cloud.de.md).

Wann immer die Cloud pausiert, durch ein Anfragelimit gebremst oder nicht
erreichbar ist, zeigen gepaarte Messwerte mit einem aktuellen lokalen Wert
diesen an, unabhängig von **Lokale Werte für vorhandene Entitäten**.

Braucht der Cloud-Zugang einer Anlage eine neue Anmeldung, ist er in den
Verbindungseinstellungen ausgeschaltet oder kann er sich beim Start nicht
anmelden, und hat die Anlage einen eingeschalteten lokalen Zugang, bleiben ihre
Entitäten bestehen:

- gepaarte Messwerte zeigen weiter aktuelle lokale Werte, auch wenn **Lokale
  Werte für vorhandene Entitäten** ausgeschaltet ist, ebenso die Entitäten je
  Quelle und die Messwerte, die nur der lokale Zugang liefert;
- gepaarte Zähler laufen über den lokalen Zugang weiter, nach der
  [Zählerregel](#zähler), sodass sie nie rückwärts zählen;
- alles andere und alle Bedienelemente sind nicht verfügbar; ein Bedienelement
  meldet den Grund (Anmeldung nötig oder Cloud gestoppt), und es wird keine
  Cloud-Anfrage gesendet;
- beim Start ohne funktionierende Anmeldung oder mit ausgeschaltetem
  Cloud-Zugang kommen die Entitäten aus dem gespeicherten Bestand, wenn die
  Cloud ihn innerhalb der letzten 30 Tage bestätigt hat; bei ausgeschaltetem
  Zugang wird überhaupt nichts von der Cloud angefragt, und die aktuellen
  Störungen kommen aus der lokalen Fehlerliste;
- das Ausschalten des Cloud-Zugangs, während Home Assistant läuft, behält die
  laufenden Entitäten, und ab dann kommen auch ihre Störungen aus der lokalen
  Fehlerliste, ohne Neustart; solange eine neue Anmeldung nötig ist oder die
  Cloud nicht antwortet, bleibt die Cloud für die Störungen zuständig, weil sie
  zurückerwartet wird (ohne Antwort behalten die Störungsentitäten kurze Zeit
  den zuletzt bestätigten Zustand, danach sind sie nicht verfügbar, siehe
  [Störungen](faults.de.md#zeitverhalten-und-zuverlässigkeit));
- sobald die Cloud wieder antwortet, übernimmt sie ohne neue Entitäten.

Eine iCom-Anlage mit eingeschaltetem lokalem iCom-Zugang ist die Ausnahme
(#166): Mit ausgeschaltetem Cloud-Zugang wird sie vollständig über den
lokalen Zugang gelesen, genau wie eine Anlage, deren Cloud-Zugang entfernt wurde
([Ohne Cloud-Konto](icom-local-access.de.md#ohne-cloud-konto)): dieselben Geräte
und Entitäten mit denselben IDs, die Bedienelemente und die Störungsliste über
den lokalen Zugang, nichts wird von der Cloud angefragt, und **Anlage neu
durchsuchen** sucht über den Zugang. Das gilt beim Start und wenn der
Cloud-Zugang ausgeschaltet wird, während Home Assistant läuft. Wird der
Cloud-Zugang wieder eingeschaltet, wird die Anlage weiter über den lokalen
Zugang gelesen, bis die Cloud ihre ersten Werte geliefert hat; dann übernimmt
die Cloud dieselben Entitäten. Fällt die Cloud in der Zwischenzeit aus, zeigt
der Zugang *nicht erreichbar*, und die Entitäten behalten ihre lokalen Werte;
die Störungsanzeige bleibt, wie sie übergeben wurde, bis die Cloud übernimmt,
sodass eine in der Zwischenzeit auftretende Störung nicht doppelt gemeldet wird.
Ein Cloud-Zugang, der entfernt und wieder hinzugefügt wird, beginnt dagegen neu,
wie jeder hinzugefügte Cloud-Zugang: Die Entitäten bleiben, zeigen aber kurze
Zeit keine Werte, bis die Cloud die Anlage gelesen hat. Mit ausgeschaltetem
lokalem Zugang gelten die Regeln oben; ist der lokale Zugang pausiert oder nicht
erreichbar, wartet die Anlage auf ihn.

Um die Cloud eine Zeit lang oder dauerhaft zu stoppen, schalte den Cloud-Zugang
aus, statt ihn zu entfernen: Die Anmeldung bleibt gespeichert, und der Schalter
bringt die Cloud zurück. Für eine iCom-Anlage mit eingeschaltetem lokalem Zugang
ist ein ausgeschalteter Cloud-Zugang voller Betrieb über den lokalen Zugang,
auch dauerhaft; der einzige Unterschied zu einem entfernten Cloud-Zugang ist,
dass die Anmeldung gespeichert bleibt und die Cloud über den Schalter
zurückkommt.

Eine Cloud, die für einen oder zwei Zyklen nicht antwortet, hinterlässt keinen
Fehler im Protokoll: Die fehlgeschlagenen Zyklen eines Ausfalls sind
Debug-Meldungen. Sobald der Ausfall fünf Minuten gedauert hat und mindestens
drei Zyklen in Folge fehlgeschlagen sind, nennt ein Fehler den Grund (zum
Beispiel `no usable resources (timeout)`), wie lange er schon dauert und wie
viele Zyklen fehlgeschlagen sind; der Rest dieses Ausfalls bleibt auf
Debug-Ebene. Die Warnung, wenn die Schutzpause beginnt, und die Info-Zeile, wenn
die Cloud wieder antwortet, bleiben wie bisher. Nur ein Zyklus, der tatsächlich
die Cloud gefragt hat, beendet einen Ausfall: Eine Minute, in der nichts fällig
war, zum Beispiel weil die angezeigten Messwerte vom lokalen Zugang kommen,
zählt weder als Fehlschlag noch startet sie die Kulanzzeit neu.

### Eine nur mit lokalem Zugang eingerichtete Anlage

Eine mit **Nur lokaler Zugang** hinzugefügte Anlage hat von Anfang an keinen
Cloud-Zugang. Sie wird so angezeigt, wie es unten für einen entfernten
Cloud-Zugang beschrieben ist: schreibgeschützt aus ihren lokalen Messwerten,
unter ihrer Gateway-ID (derselben ID, die die Cloud verwendet), mit dem
Hersteller und dem Reglermodell, die ihr Gateway bei der Einrichtung gemeldet
hat. Ein so eingerichtetes iCom-Gateway ist die Ausnahme: Es wird vollständig
vom Gateway gelesen und über seinen lokalen Zugang bedient ([Ohne
Cloud-Konto](icom-local-access.de.md#ohne-cloud-konto)).

#### Die Cloud später hinzufügen

Der Cloud-Zugang lässt sich später in den Optionen desselben Eintrags hinzufügen
(**Cloud-Zugang verbinden**) oder, wenn der Eintrag bereits einen Cloud-Zugang
hat, durch Auswahl der Anlage in der Anlagenauswahl dieses Zugangs. Die Auswahl
der Anlage verbindet sie als dieselbe Anlage mit der Cloud; eine zweite Anlage
wird nie angelegt. Auswahlen, die keine solche Anlage enthalten, werden wie
bisher gespeichert, ohne Anfrage:

- vor dem Speichern werden die Anlageninformationen der Cloud und die über den
  laufenden lokalen Zugang gelesenen Anlageninformationen verglichen; die
  Gateway-IDs müssen gleich sein, und mindestens ein Modul muss genau
  übereinstimmen. Die Gateway-ID allein verbindet nie eine Anlage. Eine Anlage
  mit einem iCom-Gateway, die ohne Cloud-Konto eingerichtet wurde, wird anhand
  der Messwerte verglichen, die eine iCom-Einrichtung vergleicht (Versionen,
  Typ, Außentemperatur, Druck, Starts), jetzt gelesen über ihren laufenden
  iCom-Zugang und aus der Cloud: Wie bei der Einrichtung eines iCom-Zugangs
  führt nur ein eindeutiger Widerspruch zur Ablehnung. Ein Wert, den das
  Gateway zu spät beantwortet, wird ausgelassen; meldet es sich ausgelastet,
  wird es nichts weiter gefragt (der Zugang hält die erbetene Pause ein), und
  die bis dahin gelesenen Werte entscheiden. Ein Gateway ohne eigene Kennung
  wird zuerst nach seinen Livewerten gefragt und braucht außerdem rechtzeitig
  einen davon (Außentemperatur, Druck oder Starts); fehlt er, bittet der
  Dialog, es gleich noch einmal zu versuchen;
- der lokale Zugang muss eingeschaltet sein, laufen und erreichbar sein (ein
  iCom-Zugang außerdem mit erkanntem Gateway und nicht pausiert). Sonst bittet
  der Dialog, ihn einzuschalten und erreichbar zu machen oder ihn neu
  einzurichten, und speichert nichts. Kurz nach einem Start von Home Assistant,
  solange der iCom-Zugang sein Gateway noch nicht wieder erkannt hat, oder kurz
  vor oder während einer Pause, um die das ausgelastete Gateway gebeten hat,
  bittet der Dialog stattdessen, es gleich noch einmal zu versuchen. Solange ihn die regulären lokalen Abfragen
  beschäftigen, wartet der Vergleich einige Male, bis er an der Reihe ist;
  bleibt er beschäftigt, bittet der Dialog, es gleich noch einmal zu versuchen;
- beschreiben beide nicht dieselbe Anlage, zeigt die Auswahl einen Fehler und
  speichert nichts. Wird die Anlage abgewählt, bleibt sie, wie sie ist,
  schreibgeschützt aus ihrem lokalen Zugang;
- nach dem Verbinden übernimmt die Cloud dieselben Entitäten, Geräte und
  dieselbe Störungsliste, fügt ihre Bedienelemente hinzu, und der lokale Zugang
  läuft weiter; er startet einmal neu, weil sich seine Anlage geändert hat. Der
  Vergleich wird gespeichert, sodass eine spätere erneute Einrichtung des
  lokalen Zugangs keinen neuen Cloud-Vergleich braucht. Rein lokale Sensoren von
  Messwerten, die die Cloud jetzt anbietet, laufen als Sensoren der Cloud
  weiter, mit ihrem aufgezeichneten Verlauf, wo das eindeutig ist (siehe
  [Entitäten](entities.de.md)).

Eine in einem Eintrag lokal eingerichtete Anlage lässt sich nicht in einem
anderen Eintrag über die Cloud hinzufügen; füge den Cloud-Zugang in dem Eintrag
hinzu, der die Anlage enthält. Vorerst lässt sich über alle Einträge hinweg nur
ein Cloud-Zugang einrichten; hält also ein anderer Eintrag bereits den
Cloud-Zugang des Kontos, wird das Hinzufügen eines Cloud-Zugangs zum Eintrag mit
der lokal eingerichteten Anlage abgelehnt.

### Den Cloud-Zugang entfernen

Das Entfernen des Cloud-Zugangs löscht seine Anmeldung und seine Verbindung zu
den Anlagen. Die Entitäten bleiben in Home Assistant:

- eine Anlage, die ausgewählt war und einen eingeschalteten lokalen Zugang hat,
  zeigt weiter ihre lokalen Messwerte, schreibgeschützt und ohne Bedienelemente,
  wie unter [Länger als 30 Tage ohne Cloud](#länger-als-30-tage-ohne-cloud)
  beschrieben, unter denselben Entitäten; das gilt auch nach einem Neustart;
  solange ihr lokaler Zugang ausgeschaltet ist, sind die Entitäten nicht
  verfügbar, und sie zeigen wieder lokale Messwerte, sobald er eingeschaltet
  wird; eine Anlage mit lokalem iCom-Zugang läuft stattdessen als Anlage ohne
  Cloud-Konto weiter ([Ohne
  Cloud-Konto](icom-local-access.de.md#ohne-cloud-konto));
- jede andere Anlage behält ihre Entitäten ohne aktuelle Werte;
- nach einer neuen Anmeldung, die dieselbe Anlage auswählt, übernimmt die Cloud
  wieder dieselben Entitäten und setzt die Störungsliste aus der lokalen fort;
  eine Anmeldung, die sie nicht auswählt, lässt sie ihre lokalen Messwerte
  zeigen. Ist kein Vergleich der Anlage mit der Cloud gespeichert, ist zuerst
  derselbe neue Vergleich nötig wie beim [späteren Hinzufügen der
  Cloud](#die-cloud-später-hinzufügen).

Eine Anlage, die vor dem Entfernen des Zugangs abgewählt oder vergessen wurde,
bleibt ausgeblendet.

Ohne lokalen Zugang oder nachdem der lokale Zugang ausgeschaltet wurde, sind die
Entitäten dieser Anlage wie bisher nicht verfügbar. Warmwasser- und
Klimaentitäten sind Bedienelemente und folgen der Cloud; ihre aktuelle
Temperatur bleibt über den entsprechenden Sensor sichtbar.

### Länger als 30 Tage ohne Cloud

Der gespeicherte Bestand wird bis zu 30 Tage nach der letzten Bestätigung durch
die Cloud verwendet. Nichts bestätigt ihn, solange der Cloud-Zugang
ausgeschaltet ist, eine neue Anmeldung braucht oder die Cloud nicht antwortet.
Sobald er älter als 30 Tage ist, kommen die Entitäten der Anlage allein aus
ihren lokalen Messwerten:

- mit ausgeschaltetem Cloud-Zugang oder bei einer Anlage, die aus dem Bestand
  gestartet wurde, weil eine neue Anmeldung nötig war, in diesem Moment, während
  Home Assistant läuft;
- sonst (zum Beispiel bei einer Cloud, die nicht mehr antwortet oder eine neue
  Anmeldung braucht, nachdem sie geantwortet hatte) beim nächsten Start.

Dann:

- jeder lesbare lokale Messwert wird zu einer Entität; Kennungen, Adressen,
  Namen und Netzwerkdaten nie;
- Messwerte, die die Cloud angeboten hat, behalten ihre Entitäten und IDs,
  sodass ihr Verlauf weiterläuft; die übrigen Messwerte sind eigene rein lokale
  Sensoren, wie unter [Messwerte, die nur der lokale Zugang
  liefert](entities.de.md#werte-die-nur-der-lokale-zugang-liefert) beschrieben;
- die Entitäten sind schreibgeschützt: Es gibt keine Bedienelemente, nichts wird
  geschrieben, und sie fragen nichts bei der Cloud an (ein eingeschalteter
  Cloud-Zugang versucht wie bisher weiter, sie zu erreichen);
- ein Messwert, der nicht aktuell ist, ist nicht verfügbar, aber seine Entität
  bleibt; ein Zahlen-Messwert, der eine Fehlermarkierung meldet, zeigt keinen
  Wert;
- Zähler laufen nur von einem zuvor angezeigten Zählerstand weiter: Ohne einen
  bleiben sie nicht verfügbar, und sie zeigen nie eine Zahl unter der zuletzt
  angezeigten. Ein Zähler, den die Cloud für die Anlage nie angeboten hat (nur
  mit dem lokalen Zugang eingerichtet), beginnt mit seinem ersten lokalen
  Messwert;
- die aktuellen Störungen kommen aus der lokalen Fehlerliste;
- die Beschreibungen der Messwerte der Cloud (Typ, Einheit, erlaubte Werte,
  Grenzen, nie ein Wert) bleiben erhalten, bis die Anlage abgewählt oder ihr
  Gateway vergessen wird; eine Beschreibung wird nur verwendet, wo sie zur
  lokalen Antwort passt.

Eine nötige Anmeldung bleibt nötig, und ihre Reparatur bleibt offen. Die
Entitäten aus den lokalen Messwerten bleiben, bis die Cloud wieder antwortet;
dann übernimmt die Cloud dieselben Entitäten, und ihre Störungsliste setzt die
lokale fort. Eine Störung, die sich in der kurzen Zeit zwischen dem Start der
Cloud und ihrer ersten Antwort ändert, wird einmal gemeldet, von der Cloud.

## Der Cloud-Zugang einer Anlage

Eine Anlage nutzt höchstens einen Cloud-Zugang: das App-Konto (SingleKey ID)
oder die Open Web API, einen eigenen Schlüssel für K30/K30RF- und
K40/K40RF-Gateways
([Open Web API](open-web-api.de.md#open-web-api-grenzen-schlüssel-erneuern-fehlerbilder)).
Zusammen mit dem lokalen Zugang ergibt das fünf Wege. Welcher zu einer Anlage
passt: [Welcher Zugang passt zu mir?](access-guide.de.md).

### Die fünf Wege

| Weg | Werte | Änderungen | Gateways |
| --- | --- | --- | --- |
| **App-Konto und lokaler Zugang** | gepaarte Messwerte nach den Regeln oben; alles andere über das App-Konto | über das App-Konto (iCom: siehe [Schreiben](#schreiben)) | K40/K40RF, iCom |
| **Open Web API und lokaler Zugang** | vom lokalen Zugang nach den Regeln oben; die Open Web API liest ihre Einstellungen und springt für gepaarte Messwerte ein, solange der lokale Zugang ausfällt, höchstens einmal je Hauptintervall | die bis zu 10 Einstellungen der Open Web API; alles andere ist gesperrt über diesen Zugang oder ohne Quelle | K40/K40RF |
| **App-Konto** | über das App-Konto | über das App-Konto | jedes Gateway und Gerät |
| **Open Web API** | über die Open Web API im Rahmen der Anfragen des Tages des Gateways, Hauptwerte etwa alle 15 Minuten | die bis zu 10 Einstellungen der Open Web API | K30/K30RF, K40/K40RF |
| **Nur lokaler Zugang** | vom lokalen Zugang | iCom: über den lokalen Zugang; K40/K40RF: keine | K40/K40RF, iCom |

Unter der Open Web API werden lokale Einzel-Entitäten, deren Pfad auch die Open
Web API liefert, weiter von ihr gespeist; die übrigen haben dann keine Quelle
und behalten ihre Entität und ihren Verlauf. Zeitprogramme und Urlaube haben
unter der Open Web API keine Quelle.

### Cloud-Zugang einer Anlage ändern

Unter **Konfigurieren → Verbindungen →** der Zugang zieht *Cloud-Zugang einer
Anlage ändern* eine Anlage zwischen dem App-Konto und der Open Web API um:
Anlage und neue Art wählen, anmelden oder den Schlüssel eingeben, die Seite
*Was sich ändert* lesen, bestätigen. Die Regel „ein Cloud-Zugang je Anlage“
gilt vorher und nachher; andere Anlagen des Eintrags behalten ihren Zugang.

- **App-Konto und lokaler Zugang → Open Web API und lokaler Zugang:** Die
  Einstellungen der Open Web API bleiben änderbar, jetzt über sie; die übrigen
  Bedienelemente des App-Kontos bleiben lesbar, sind aber gesperrt über diesen
  Zugang, oder haben keine Quelle. Das Thermostat ändert seinen Sollwert nur in
  der Betriebsart manuell; die Solltemperatur des Warmwasserbereiters ist nicht
  änderbar. Zähler des App-Kontos enden, die lokalen laufen weiter. Die
  Bindungen des App-Kontos für diese Anlage werden entfernt, mit dem Schalter
  *alte Anmeldung entfernen* auch die Anmeldung selbst, wenn sie nichts
  anderes bedient.
- **Open Web API und lokaler Zugang → App-Konto und lokaler Zugang:** Alle
  Bedienelemente, Programme und Urlaube des App-Kontos kommen zurück. Eine
  gespeicherte Anmeldung des App-Kontos braucht einen Klick; sonst meldest du
  dich im selben Dialog an, bevor etwas gespeichert wird.
- **App-Konto → Open Web API** (auch K30): Messwerte kommen über die Open Web
  API, Aufzeichnungen einmal am Tag; die Entitäten, ihre IDs und die Gerätedaten
  bleiben. Die Seite *Was sich ändert* zeigt, wie oft die Werte danach
  aktualisiert werden.
- **Open Web API → App-Konto** (auch K30): Das App-Konto durchsucht die Anlage
  neu; alle seine Bedienelemente kommen mit den Beschreibungen der App zurück.
- Ein K30 kann nur zwischen App-Konto und Open Web API wechseln; es hat keinen
  lokalen Zugang. Hin und zurück, auch am selben Tag mit einem Neustart
  dazwischen, bleiben Entitäten, Statistik und die Anfragen des Tages wie
  vorher.
- Ein Wechsel wartet, bis eine laufende Änderung einer Einstellung fertig ist,
  und geschieht nie doppelt. Eine Pause des alten Zugangs (zum Beispiel nach
  verbrauchten Anfragen des Tages) bleibt bei diesem Zugang; der neue Zugang
  startet sofort.
- Ein Eintrag kann beide Cloud-Zugänge haben: das App-Konto für Raumregler,
  Klimageräte oder Wallboxen und die Open Web API für ein K30/K40. Ihre Pausen
  sind getrennt, und ein Gateway, das über den anderen Zugang läuft, wird in der
  Auswahl nur genannt.

### Einer lokalen Anlage einen Cloud-Zugang hinzufügen

Eine nur mit lokalem Zugang eingerichtete Anlage kann einen Cloud-Zugang
bekommen ([Die Cloud später hinzufügen](#die-cloud-später-hinzufügen)):

- **mit dem App-Konto:** Die Bedienelemente des App-Kontos kommen hinzu; lokale
  Einzel-Entitäten gehen an Entitäten des App-Kontos über, wo die Zuordnung
  eindeutig ist;
- **mit der Open Web API** (K40): Die bis zu 10 Einstellungen werden änderbar,
  die Werte bleiben lokal, Zeitprogramme und Urlaube haben weiter keine Quelle;
  die Anlage wird über die gemeldeten Module zugeordnet.

Wird der lokale Zugang danach entfernt, bleibt **App-Konto** oder **Open Web
API** allein; lokale Einzel-Entitäten folgen den Regeln des nächsten
Abschnitts.

### Lokalen Zugang hinzufügen oder entfernen

- **Den lokalen Zugang entfernen** (App-Konto und lokal → App-Konto; Open Web
  API und lokal → Open Web API): Messwerte kommen vom Cloud-Zugang. Lokale
  Einzel-Entitäten bleiben: Mit einem Pfad des verbleibenden Cloud-Zugangs
  werden sie von ihm gespeist, sonst behalten sie Entität und Verlauf ohne Wert.
  Entitäten ohne Quelle, die die Integration deaktiviert hat und die niemand
  angefasst hat, lassen sich in einer Reparatur per Knopf entfernen.
- **Open Web API und lokal → Open Web API:** Die bisher lokal gelesenen Werte
  kommen jetzt über die Open Web API im Rahmen ihrer Anfragen des Tages; der
  Abfragetakt wechselt auf etwa alle 15 Minuten.
- **Open Web API → Open Web API und lokaler Zugang:** Lokale Werte kommen
  hinzu; die Open Web API liest danach nur ihre Einstellungen und, solange der
  lokale Zugang ausfällt, die gepaarten Messwerte, braucht also weniger
  Anfragen.
- **Den Cloud-Zugang entfernen** (→ nur lokaler Zugang): Die Bedienelemente des
  Cloud-Zugangs haben keine Quelle, die Werte bleiben lokal
  ([Den Cloud-Zugang entfernen](#den-cloud-zugang-entfernen)). Ausschalten
  behält die Anmeldung oder den Schlüssel; Entfernen löscht sie.
- **App-Konto → App-Konto und lokaler Zugang** und zurück verhalten sich wie
  bisher.

### Wechsel in zwei Schritten

Manche Wechsel sind zwei Schritte: **App-Konto und lokaler Zugang → Open Web
API** zum Beispiel ist zuerst ein Wechsel des Cloud-Zugangs, dann das Entfernen
des lokalen Zugangs; **Open Web API und lokaler Zugang → App-Konto**, **App-Konto
→ Open Web API und lokaler Zugang** und **Open Web API → App-Konto und lokaler
Zugang** gehen genauso. Jeder Schritt wird für sich geprüft, und die Anlage ist
dazwischen vollständig.

### Was nach einem Wechsel bleibt

- Die Entitäts-IDs, ihr Verlauf und Automationen bleiben; kein Gerät und keine
  Entität in Benutzung wird entfernt.
- Ein Wert, der lesbar, über den aktiven Zugang aber nicht änderbar ist, ist
  gesperrt über diesen Zugang; eine Funktion ohne Quelle ist nicht verfügbar.
  Ein Dienstaufruf an ein solches Bedienelement scheitert mit einer Meldung, nie
  still.
- Keine Entität mit Wert wird während des Wechsels nicht verfügbar; Zähler
  laufen nie rückwärts.
- Nach **App-Konto → Open Web API → App-Konto** sind die Beschreibungen der App
  dieselben wie vorher; die Open Web API überschreibt keine davon.
- Aufzeichnungen: Die gröbere Quelle füllt nur Lücken; feinere, schon
  gespeicherte Werte bleiben.

## Entscheidungstabelle

| Cloud-Messwert | Lokaler Messwert | Option | Angezeigt |
| --- | --- | --- | --- |
| aktuell | aktuell | an | lokal |
| aktuell | aktuell, anderer Wert | an | lokal |
| aktuell | fehlt oder abgelaufen | an | Cloud |
| aktuell | ungültig, anderer Typ oder andere Einheit | an | Cloud |
| aktuell | Zuordnung deaktiviert | an | Cloud |
| aktuell | aktuell | aus | Cloud |
| abgelaufen | aktuell | an | lokal |
| abgelaufen | fehlt | an | nicht verfügbar |
| keine Antwort (Zeitüberschreitung, 429, 5xx) | aktuell | an | lokal |
| keine Antwort (Zeitüberschreitung, 429, 5xx) | fehlt | an | letzter Cloud-Wert bis zu seiner Grenze |
| beendet (403/404, ungültige Daten) | aktuell | an | lokal |
| beendet (403/404, ungültige Daten) | fehlt | an | nicht verfügbar |
| Anmeldung nötig oder Zugang ausgeschaltet, lokaler Zugang eingeschaltet | aktuell | an | lokal |
| Anmeldung nötig oder Zugang ausgeschaltet, lokaler Zugang eingeschaltet | fehlt | an | nicht verfügbar |
| keine Antwort, pausiert oder durch Anfragelimit gebremst | aktuell | aus | lokal |
| Anmeldung nötig oder Zugang ausgeschaltet, lokaler Zugang eingeschaltet | aktuell | aus | lokal |
| Verbindung gestoppt ohne eingeschalteten lokalen Zugang | beliebig | an | nicht verfügbar |
| Ressource zurückgezogen | beliebig | an | nicht verfügbar |
| abgelaufen | aktuell | aus | nicht verfügbar |

Jede Zeile ist durch einen Test abgedeckt. Die Diagnose zeigt je Anlage, wie
viele geeignete Entitätsquellen lokale oder Cloud-Werte verwenden und warum
Cloud-Werte verwendet werden (`cloud_reasons`). Eine lokale Antwort, die die
Kennung eines fehlenden Fühlers ist (ein offener Eingang, `open` oder sein
Zehntel wie -3276,8, und `na` des Anlagendrucks), zählt als `sensor_missing`
(Fühler fehlt) statt `local_invalid`: eine erwartete Antwort einer Anlage ohne
diesen Fühler, kein Fehler und keine Warnung.
