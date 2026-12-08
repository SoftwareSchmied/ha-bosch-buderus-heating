# Startzähler

Die Integration zeigt den allgemeinen Startzähler
`/heatSources/numberOfStarts` und die Startzähler der einzelnen
Wärmeerzeuger. Jeder Zähler bleibt an seine eigene Ressource gebunden: Die
Integration nimmt nicht an, dass alle Heizungsanlagen austauschbare Zähler
liefern.

## Unterstützter Vertrag

Die allgemeine Ressource verwendet `floatValue` und erscheint als
Diagnosesensor. Die Pfade einzelner Wärmeerzeuger unterstützen den skalaren
`floatValue` von WDDW2 sowie das ConnectKey-Format `emonValue` mit den
bekannten Teilen `total`, `ch`, `cooling`, `dhw` und `pool`; die beiden
Formate werden getrennt geprüft. Mehrteilige Werte dürfen als Objekt oder als
Liste von Objekten kommen. Die Teile dürfen auch als Liste von bis zu acht
Objekten in `value` kommen, wie ein TC100.2 sie meldet (zum Beispiel ein
Objekt mit `total`, `ch` und `dhw`); eine längere oder leere Liste oder eine
Liste mit etwas anderem als Objekten bleibt `invalid_structure`. Nur bekannte
Teile werden zu Entitäten. Leere oder unvollständige unterstützte Antworten
behalten feste Teil-Entitäten. Zuordnung und Prüfung der WDDW2-Typen sind in
[WDDW2-Typen](wddw2-types.md) dokumentiert.

Die Integration akzeptiert numerische, endliche, nicht negative ganze
Zählerstände ohne Einheit oder mit der einheitenlosen Angabe `other`.
Ganzzahlige und ganze Gleitkomma-Darstellungen ergeben dieselbe ganze Zahl.
Zeichenketten und Wahrheitswerte werden zurückgewiesen. Die Integration rundet
nicht (abgesehen vom unten beschriebenen Rundungsfehler), schneidet nicht ab,
summiert keine Teile, füllt fehlende Werte nicht mit null und ersetzt keine
Quelle durch eine andere. Zählerstände über `2**53 - 1` werden zurückgewiesen,
um verlustbehaftete Zahlenspeicherung im weiteren Verlauf zu vermeiden; das ist
eine Genauigkeitsgrenze der Integration, kein Höchstwert eines bestimmten
Geräts.

Umgebende Leerzeichen in Zählereinheiten werden vor der Prüfung ignoriert. Ein
einzelnes Leerzeichen, Tabulatoren und geschützte Leerzeichen gelten als leere
Einheit; auch `other` mit umgebenden Leerzeichen wird akzeptiert. Tatsächliche
Einheiten wie `C` und `kWh` und unerwarteter Text werden zurückgewiesen. Diese
Regel gilt für den allgemeinen Zähler und für die unterstützten
`emonValue`-Zähler einzelner Wärmeerzeuger. Die Behandlung der Einheiten
anderer Sensoren ändert sie nicht.

Auch ein Wort für eine reine Anzahl gilt als leere Einheit, unabhängig von
Groß- und Kleinschreibung: `other`, `count`, `starts`, `1`, `x` und `pcs`.
Ein ganzer Zählerstand darf auch als `integerValue` kommen. Ein Wert, der
weniger als ein Millionstel von einer ganzen Zahl abweicht, ist diese ganze
Zahl (ein mit Rundungsfehler geschriebener Zählerstand); jeder andere
Bruchteil bleibt `not_integer`. Ein Einheitenfeld, das kein Text ist, gilt als
nicht gemeldet (siehe
[Gültigkeit von Werten](reading-validity.de.md#tolerant-gelesene-formen)).
Getestet mit konstruierten Antworten; an einem echten Gateway noch nicht
bestätigt.

Die optionale Liste `state` liefert numerische Fehlerkennwerte nur für
`short`, `open`, `overflow`, `underflow` und `invalid`. Ein passender
Kennwert macht die Lesung unbekannt. Fehlende, leere oder als null gemeldete
optionale Metadaten sind erlaubt. Ein `state`, der keine Liste ist, macht
Zählerlesungen unbekannt. Für eine lange Liste gilt das nicht: Von einer
Liste mit mehr als 256 Einträgen zählen die ersten 256, und ein einzelner
unlesbarer Eintrag (einer, der kein Objekt ist, oder ein Kennwert, der keine
Zahl enthält) bleibt außen vor, während die Kennwerte der übrigen Einträge
weiter zählen; ein als Text angegebener Kennwert, der eine Zahl enthält
(`"-3276.8"`), kennzeichnet diese Zahl. Unbekannte Felder, auch Zustände, die
keine Fehler bezeichnen, werden nicht zu pauschalen Ausschlüssen von Zahlen.
Ein erklärtes `off: 0` verwirft deshalb die Null nicht, und ein berechtigtes
`32767.0` bleibt ein Zählerstand. Nur die begrenzten numerischen Kennwerte
werden behalten, kein beliebiger Inhalt der Zustände.

Jede Antwort ersetzt die Metadaten der vorherigen. Eine gültige Antwort ohne
einen alten Kennwert kann die Lesung wiederherstellen. Widersprüchliche Werte
für denselben bekannten Teil machen diesen Teil unbekannt; andere gültige
Teile bleiben nutzbar. Gleiche gültige Doppelte werden akzeptiert. Ein
fehlerhafter Teil einer mehrteiligen Antwort, der sich nicht zuordnen lässt,
macht die Teilwerte dieser Antwort unbekannt.

## Identität, Verfügbarkeit und Statistik

Der allgemeine Zähler hat die Identität `gateway:heatSources:numberOfStarts`,
die Teile einer Quelle haben `gateway:heatSources:hsN:numberOfStarts:part` und
der skalare Wert einer Quelle `gateway:heatSources:hsN:numberOfStarts`. Der
skalare Wert übernimmt nie die Identität oder die Statistik des mehrteiligen
Gesamtwerts. Die Wiederherstellung aus der Registrierung behält beide
Identitäten, wenn ein Gerät beide Formate gemeldet hat; nur das gerade passende
Format kann einen Wert liefern. Jede unterstützte Quelle wird für sich angelegt
und ist beim ersten Anlegen standardmäßig aktiviert; fällt eine Quelle aus,
entsteht nie eine zusätzliche allgemeine Entität. Ein Teil, der in der Lesung,
aus der die Entität angelegt wird, nicht vorkommt (zum Beispiel `cooling` an
einem Gaskessel), wird deaktiviert angelegt, wie `pool`; es entscheidet der
Schlüssel, nicht sein Wert. Ohne brauchbare Lesung (leer oder in einer Form,
die nicht gelesen wird) behalten die Teile diese Standardwerte. Der allgemeine
Zähler `/heatSources/numberOfStarts` wird deaktiviert angelegt, wenn die
Anlage genau einen Wärmeerzeuger meldet: Er zählt dann dieselben Starts wie
dessen `total`. Bestehende Entscheidungen in der Registrierung, auch
deaktivierte Entitäten, bleiben unverändert, auch wenn die Erkennung einen
Zähler eine Zeit lang nicht findet. Gleiche Werte belegen nicht die gleiche
Bedeutung. Eine Quellnummer allein kennzeichnet keinen Kessel und keine
Wärmepumpe.

Eine erfolgreiche Antwort mit unbrauchbarer Lesung ergibt `unknown`. Ein
gescheitertes Lesen ergibt `unavailable`. In keinem der beiden Fälle wird
eine künstliche Null veröffentlicht. Der letzte erfolgreiche Inhalt kann für
die Buchführung der Wiederherstellung im Speicher bleiben, ein nicht
verfügbarer Zähler gibt ihn aber nicht als aktuelle Lesung aus.

Die Zustandsklasse ist `TOTAL_INCREASING`. Ein kleinerer gültiger Rohwert
wird unverändert weitergegeben, sodass Home Assistant seine normale Behandlung
von Rücksetzungen anwendet. Die Integration legt keine Versätze an und
schreibt keine bestehenden Statistiken um. Eine kleinere Lesung allein belegt
nicht, ob ein Gerät seinen Zähler tatsächlich zurückgesetzt hat. Zum Beispiel
ergeben die Zählerstände 100, 105 und 110 eine Summe von 10, auch mit einem
erklärten Fehlerkennwert und einer nicht verfügbaren Lesung dazwischen; ein
anschließender Zählerstand von 3 ergibt über die Rücksetzungsbehandlung von
Home Assistant eine Summe von 13.

## Wiederherstellung und Anfragekosten

Genau die unterstützten Identitäten werden wiederhergestellt, und nur
innerhalb ihres Konfigurationseintrags und Gateways. Wiederhergestellte Pfade
kommen zu den begrenzten Wurzeln der Erkennung hinzu. Ein
Registrierungseintrag liefert die Form der Entität, nie eine frische Lesung.
Aktuelle Schema- und Zählerdaten kommen nur aus tatsächlich erfolgreichen
Antworten.

Akzeptierte Quell-IDs behalten ihre genaue Schreibweise, auch mit Punkten und
Nicht-ASCII-Zeichen; Anlegen und Wiederherstellung prüfen sie gleich. Segmente,
die das Verzeichnis verlassen, leere IDs, Abfrage- oder Fragmentanteile und
mehrdeutige Entitätskennungen werden zurückgewiesen.

Registrierte Pfade und ausdrücklich verwiesene Pfade, die die Erkennung
versucht hat, bleiben für die Wiederherstellung geeignet. Gescheiterte
optionale Suchen und Verweise, die wegen der Grenzen der Erkennung nicht
versucht wurden, werden nicht aufgenommen. Alle Wiederherstellungspfade
teilen sich das Budget von 512 verschiedenen Pfaden. Es gelten die Grenze von
acht Ebenen bei der Erkennung und höchstens 30 Pfade je Sammelanfrage.

Die Wiederherstellung nutzt die langsame Gruppe: 15 Minuten im
Standardprofil und 30 Minuten im Cloud-schonenden Profil. Ein bestätigter oder
registrierter Zähler kann sich nach einer 404 beim nächsten fälligen Lesen
seiner Gruppe erholen. Ein neu angekündigter Zähler, der noch nie erfolgreich
gelesen wurde, behält die 24-Stunden-Pause nach „nicht gefunden“. Verbotene
Antworten und Dienstausfälle folgen den normalen Pausen und Wartezeiten der
Abfrage. Eine erste verbotene Antwort ohne einen erfolgreichen Stand nutzt die
24-Stunden-Pause; eine früher erfolgreiche Ressource nutzt die Schwelle für
wiederholte verbotene Antworten, während andere fällige Ressourcen weiter
gelesen werden. Die Wiederherstellung legt keinen eigenen Wiederholungstimer
an.

Die zusätzlichen Anfragen sind durch die zusätzlich aufgenommenen Pfade
begrenzt. Ein wiederhergestellter Pfad fügt je fälligem Lesen seiner Gruppe
einen Eintrag hinzu; eine zusätzliche Sammelanfrage über HTTP entsteht nur,
wenn ein weiteres Paket nötig ist. Die normalen Wiederholungen der Übertragung
gelten. Zum Beispiel gehen 65 fällige Pfade als Sammelanfragen mit 30, 30 und
5 Einträgen hinaus, und erfolgreiche Abfragezyklen stellen keine einzelnen
GET-Anfragen.

## Diagnose und Prüfung

Die Diagnose enthält `start_counter` in den betroffenen Einträgen der
Fähigkeiten und `start_counter_recovery` je Gateway. Diese Abschnitte
beschreiben die Unterstützung des Schemas, die Gründe für abgewiesene
Lesungen, die Zahl der Kennwerte, ausstehende Lesungen und den Stand der
Ressourcengrenzen. Sie exportieren keine Zählerstände, keine rohen Kennwerte
und keinen Text unbekannter Felder. Die Bewertung der Fähigkeiten beschreibt
die aktuelle Ressource, nicht die tatsächlichen Einstellungen des Nutzers in
der Entitätsregistrierung.

CHLINDE hat an einer Buderus G125 BE ECO-21 bestätigt, dass der Zähler mit
einer Einheit aus einem einzelnen Leerzeichen seinen Wert anzeigt. Jeden Fall
der Wiederherstellung und Anlagen mit mehreren Wärmeerzeugern decken bisher
nur Tests mit synthetischen Antworten ab, noch keine echten Installationen.

Danke, CHLINDE, für die ursprüngliche Umsetzung in PR #72 und für die
Korrektur der Einheit, ihre Regressionstests und den Test an der Anlage in
[PR #75](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/pull/75).
