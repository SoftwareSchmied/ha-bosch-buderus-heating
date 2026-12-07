# Startzähler: Verhalten und Prüfung der Umsetzung

Ich habe PR #72 überarbeitet, damit fehlende allgemeine Startzähler
erscheinen, während jeder Zähler an seine eigene Ressource gebunden bleibt.
Dieser Bericht beschreibt die Umsetzung und den Umfang der Prüfung, statt
anzunehmen, dass alle Heizungsanlagen austauschbare Zähler liefern.

## Bisherige Schwächen und Korrekturen

| Bisheriges Verhalten | Folge | Änderung |
| --- | --- | --- |
| Die Integration schloss die allgemeine Ressource `/heatSources/numberOfStarts` aus. | Anlagen, die nur diesen Zähler liefern, hatten keinen passenden Sensor. | Ich zeige ihr unterstütztes skalares Format als Diagnosesensor an. |
| Der erste PR-Entwurf blendete diesen Sensor aus, sobald irgendein Zähler eines einzelnen Wärmeerzeugers die Prüfung der allgemeinen Ressource bestand. | Ein anderer Zähler konnte nützliche Daten verdrängen; ein nicht unterstützter skalarer Inhalt am Einzelpfad konnte nur leere Teilsensoren übrig lassen. | Ich prüfe die beiden Formate getrennt und halte unterstützte Quellen unabhängig voneinander. |
| Die Bereinigung der Registrierung entfernte den allgemeinen Zähler, wenn die Erkennung ihn verpasste oder ein anderer Zähler erschien. | Ein vorübergehender Fehler konnte seinen Registrierungseintrag und eigene Anpassungen verwerfen. | Ich entferne diese Bereinigungsregel und erhalte bestehende Identitäten und Aktivierungsentscheidungen. |
| Das Anlegen der Entitäten berücksichtigte nur die gerade verfügbaren Ressourcen. | Der Ausfall einer Quelle konnte später in derselben Sitzung eine zusätzliche allgemeine Entität erzeugen. | Ich lege jede unterstützte Quelle unabhängig an und verhindere Doppelte anhand ihrer festen Identität. |
| Die allgemeine Behandlung skalarer Werte behandelte fehlerartige ganzzahlige und Gleitkomma-Werte unterschiedlich und behielt erklärte Fehlerkennwerte nicht. | Ungültige Lesungen konnten zu Zählerständen werden, während ein berechtigtes `32767.0` verworfen werden konnte. | Ich nutze eine gemeinsame Zählerbewertung für Schema, Zahlenprüfung, Werte der Entitäten und Diagnose. |
| Unbekannte Teilfelder konnten zu Entitäten werden, und bei mehrfachen Feldern gewann das erste. | Unerwartete Felder oder widersprüchliche Werte konnten veröffentlicht werden. | Ich lasse nur bekannte Teile zu und weise widersprüchliche Lesungen eindeutig zurück. |
| Eine beim Start ausgelassene Ressource hatte keinen regelmäßigen Abfrageweg; ein unerwartetes Schema konnte als statisch eingeordnet werden. | Der erhaltene Registrierungseintrag allein sicherte keine Wiederherstellung. | Ich stelle die genauen registrierten Pfade wieder her und halte geeignete Pfade für die Wiederherstellung in der langsamen Abfragegruppe. |
| Die Wiederherstellung aus der Registrierung akzeptierte weniger Formen von Quell-IDs als das Anlegen der Sensoren. | Ein bestehender Zähler mit einer Quell-ID mit Punkt oder Nicht-ASCII-Zeichen konnte nach einem gescheiterten Lesen beim Start seine Wiederherstellung verlieren. | Ich nutze dieselbe Pfadprüfung für Anlegen und Wiederherstellung und teste den vollständigen Ablauf mit der tatsächlichen Umsetzung der Erkennung. |

## Unterstützter Vertrag

Die allgemeine Ressource verwendet `floatValue`. Die Pfade einzelner
Wärmeerzeuger unterstützen den skalaren `floatValue` von WDDW2 sowie das
ConnectKey-Format `emonValue` mit den bekannten Teilen `total`, `ch`,
`cooling`, `dhw` und `pool`. Die Auswertung behält die bestehenden
Darstellungen mehrteiliger Werte als Objekt oder als Liste von Objekten bei.
Ab 0.9.0 dürfen die Teile auch als Liste von bis zu acht Objekten in `value`
kommen, wie ein TC100.2 sie meldet (zum Beispiel ein Objekt mit `total`, `ch`
und `dhw`); eine längere oder leere Liste oder eine Liste mit etwas anderem
als Objekten bleibt `invalid_structure`. Leere oder unvollständige
unterstützte Antworten behalten feste Teil-Entitäten.
Die WDDW2-Erweiterung ist in v0.8.2-beta.5 enthalten; ihre Zuordnung und
Prüfung sind in [P01: WDDW2-Typen](wddw2-types.md) dokumentiert.

Ich akzeptiere numerische, endliche, nicht negative ganze Zählerstände ohne
Einheit oder mit der einheitenlosen Angabe `other`. Ganzzahlige und ganze
Gleitkomma-Darstellungen ergeben dieselbe ganze Zahl. Zeichenketten und
Wahrheitswerte werden zurückgewiesen. Ich runde nicht (abgesehen vom unten
beschriebenen Rundungsfehler), schneide nicht ab, summiere keine Teile, fülle
fehlende Werte nicht mit null und ersetze keine Quelle durch eine andere.
Zählerstände über `2**53 - 1` werden zurückgewiesen, um verlustbehaftete
Zahlenspeicherung im weiteren Verlauf zu vermeiden; das ist eine
Genauigkeitsgrenze der Integration, kein Höchstwert eines bestimmten Geräts.

Ab 0.8.2-beta.4 ignoriere ich umgebende Leerzeichen in Zählereinheiten, bevor
ich sie prüfe. Ein einzelnes Leerzeichen, Tabulatoren und geschützte
Leerzeichen gelten als leere Einheit; auch `other` mit umgebenden
Leerzeichen wird akzeptiert. Tatsächliche Einheiten wie `C` und `kWh` und
unerwarteter Text werden weiterhin zurückgewiesen. Diese Regel gilt für den
allgemeinen Zähler und für die unterstützten `emonValue`-Zähler einzelner
Wärmeerzeuger. Die Behandlung der Einheiten anderer Sensoren ändert sie nicht.

Ab 0.9.3-beta.6 gilt auch ein Wort für eine reine Anzahl als leere Einheit,
unabhängig von Groß- und Kleinschreibung: `other`, `count`, `starts`, `1`,
`x` und `pcs`. Ein ganzer Zählerstand darf auch als `integerValue` kommen.
Ein Wert, der weniger als ein Millionstel von einer ganzen Zahl abweicht, ist
diese ganze Zahl (ein mit Rundungsfehler geschriebener Zählerstand); jeder
andere Bruchteil bleibt `not_integer`. Ein Einheitenfeld, das kein Text ist,
gilt als nicht gemeldet (siehe
[Gültigkeit von Werten](reading-validity.de.md#reported-forms-read-tolerantly)).
Getestet mit konstruierten Antworten; an einem echten Gateway noch nicht
bestätigt.

Die optionale Liste `state` liefert numerische Fehlerkennwerte nur für
`short`, `open`, `overflow`, `underflow` und `invalid`. Ein passender
Kennwert macht die Lesung unbekannt. Fehlende, leere oder als null gemeldete
optionale Metadaten sind erlaubt. Ein `state`, der keine Liste ist, macht
Zählerlesungen unbekannt. Seit 0.9.3-beta.8 gilt das für eine längere Liste
nicht mehr: Von einer Liste mit mehr als 256 Einträgen zählen die ersten 256
(vorher machten mehr als 32 Einträge die Lesung unbekannt), und ein einzelner
unlesbarer Eintrag (einer, der kein Objekt ist, oder ein Kennwert, der keine
Zahl enthält) bleibt außen vor, während die Kennwerte der übrigen Einträge
weiter zählen; ein als Text angegebener Kennwert, der eine Zahl enthält
(`"-3276.8"`), kennzeichnet diese Zahl. Unbekannte Felder, auch Zustände, die
keine Fehler bezeichnen, werden nicht zu pauschalen Ausschlüssen von Zahlen.
Ein erklärtes `off: 0` verwirft deshalb die Null nicht. Nur die begrenzten
numerischen Kennwerte werden behalten, kein beliebiger Inhalt der Zustände.

Jede Antwort ersetzt die Metadaten der vorherigen. Eine gültige Antwort ohne
einen alten Kennwert kann die Lesung wiederherstellen. Widersprüchliche Werte
für denselben bekannten Teil machen diesen Teil unbekannt; andere gültige
Teile bleiben nutzbar. Gleiche gültige Doppelte werden akzeptiert. Ein
fehlerhafter Teil einer mehrteiligen Antwort, der sich nicht zuordnen lässt,
macht die Teilwerte dieser Antwort unbekannt.

## Identität, Verfügbarkeit und Statistik

Ich erhalte die allgemeine Identität `gateway:heatSources:numberOfStarts` und
die Identitäten der Quellen `gateway:heatSources:hsN:numberOfStarts:part`.
Der neue skalare Wert einer Quelle verwendet
`gateway:heatSources:hsN:numberOfStarts`. Er übernimmt nie die Identität oder
die Statistik des mehrteiligen Gesamtwerts. Die Wiederherstellung aus der
Registrierung behält beide Identitäten, wenn ein Gerät beide Formate gemeldet
hat; nur das gerade passende Format kann einen Wert liefern. Jede
unterstützte Quelle ist beim ersten Anlegen standardmäßig aktiviert. Ab 0.9.0
wird ein Teil, der in der Lesung, aus der die Entität angelegt wird, nicht
vorkommt (zum Beispiel `cooling` an einem Gaskessel), deaktiviert angelegt,
wie `pool`; es entscheidet der Schlüssel, nicht sein Wert. Ohne brauchbare
Lesung (leer oder in einer Form, die nicht gelesen wird) behalten die Teile
diese Standardwerte. Ab 0.9.0 wird der allgemeine Zähler
`/heatSources/numberOfStarts` deaktiviert angelegt, wenn die Anlage genau
einen Wärmeerzeuger meldet: Er zählt dann dieselben Starts wie dessen
`total`. Bestehende Entscheidungen in der Registrierung, auch deaktivierte
Entitäten, bleiben unverändert. Gleiche Werte belegen nicht die gleiche
Bedeutung. Eine Quellnummer allein kennzeichnet keinen Kessel und keine
Wärmepumpe.

Eine erfolgreiche Antwort mit unbrauchbarer Lesung ergibt `unknown`. Ein
gescheitertes Lesen ergibt `unavailable`. In keinem der beiden Fälle wird
eine künstliche Null veröffentlicht. Der letzte erfolgreiche Inhalt kann für
die Buchführung der Wiederherstellung im Speicher bleiben, ein nicht
verfügbarer Zähler gibt ihn aber nicht als aktuelle Lesung aus.

Die Zustandsklasse bleibt `TOTAL_INCREASING`. Ein kleinerer gültiger Rohwert
wird unverändert weitergegeben, sodass Home Assistant seine normale Behandlung
von Rücksetzungen anwendet. Ich lege keine Versätze an und schreibe keine
bestehenden Statistiken um. Eine kleinere Lesung allein belegt nicht, ob ein
Gerät seinen Zähler tatsächlich zurückgesetzt hat.

## Wiederherstellung und Anfragekosten

Ich stelle genau die unterstützten Identitäten wieder her, und nur innerhalb
ihres Konfigurationseintrags und Gateways. Wiederhergestellte Pfade kommen zu
den bestehenden, begrenzten Wurzeln der Erkennung hinzu. Ein
Registrierungseintrag liefert die Form der Entität, nie eine frische Lesung.
Aktuelle Schema- und Zählerdaten kommen nur aus tatsächlich erfolgreichen
Antworten.

Akzeptierte Quell-IDs behalten ihre genaue Schreibweise, auch mit Punkten und
Nicht-ASCII-Zeichen. Segmente, die das Verzeichnis verlassen, leere IDs,
Abfrage- oder Fragmentanteile und mehrdeutige Entitätskennungen werden
weiterhin zurückgewiesen. Die zusätzlichen ID-Varianten in den Tests sind
synthetisch und kein Beleg für eine Benennung an einer echten Installation.

Registrierte Pfade und ausdrücklich verwiesene Pfade, die die Erkennung
versucht hat, bleiben für die Wiederherstellung geeignet. Gescheiterte
optionale Suchen und Verweise, die wegen der Grenzen der Erkennung nicht
versucht wurden, werden nicht aufgenommen. Alle Wiederherstellungspfade
teilen sich das bestehende Budget von 512 verschiedenen Pfaden. Die Grenze von
acht Ebenen bei der Erkennung und höchstens 30 Pfade je Sammelanfrage bleiben
in Kraft.

Die Wiederherstellung nutzt die langsame Gruppe: 15 Minuten im
Standardprofil und 30 Minuten im cloudschonenden Profil. Ein bestätigter oder
registrierter Zähler kann sich nach einer 404 beim nächsten fälligen Lesen
seiner Gruppe erholen. Ein neu angekündigter Zähler, der noch nie erfolgreich
gelesen wurde, behält die bestehende 24-Stunden-Pause nach „nicht gefunden“.
Verbotene Antworten und Dienstausfälle behalten die bestehenden Pausen und
Wartezeiten der Abfragesteuerung. Eine erste verbotene Antwort ohne einen
erfolgreichen Stand nutzt die bestehende 24-Stunden-Pause; eine früher
erfolgreiche Ressource nutzt die bestehende Schwelle für wiederholte verbotene
Antworten. Die Wiederherstellung legt keinen neuen Wiederholungstimer an.

Die zusätzlichen Anfragen sind durch die zusätzlich aufgenommenen Pfade
begrenzt. Ein wiederhergestellter Pfad fügt je fälligem Lesen seiner Gruppe
einen Eintrag hinzu; eine zusätzliche Sammelanfrage über HTTP entsteht nur,
wenn ein weiteres Paket nötig ist. Bestehende Wiederholungen der Übertragung
gelten weiter. Die Tests prüfen einen einzelnen fälligen Pfad und eine Last
von 65 Pfaden, aufgeteilt in 30, 30 und 5 Einträge, und bestätigen, dass diese
erfolgreichen Abfragezyklen keine einzelnen GET-Anfragen stellen.

## Diagnose und Prüfung

Schema 15 ergänzt `start_counter` in den betroffenen Einträgen der
Fähigkeiten und `start_counter_recovery` je Gateway. Diese Abschnitte
beschreiben die Unterstützung des Schemas, die Gründe für abgewiesene
Lesungen, die Zahl der Kennwerte, ausstehende Lesungen und den Stand der
Ressourcengrenzen. Sie exportieren keine Zählerstände, keine rohen Kennwerte
und keinen Text unbekannter Felder. Die Bewertung der Fähigkeiten beschreibt
die aktuelle Ressource, nicht die tatsächlichen Einstellungen des Nutzers in
der Entitätsregistrierung.

Ich habe zuerst 20 gezielte Regressionsfälle am ursprünglichen PR-Stand
`d1028732955db93d3c33887beee529f2da0a6a0a` ausgeführt: 17 schlugen fehl, 3
bestanden. Die fehlschlagenden Fälle betrafen das Ausblenden von Quellen, das
Entfernen aus der Registrierung, ungültige Zahlenwerte, erklärte
Fehlerkennwerte, unbekannte Felder, widersprüchliche Teile und Ausfälle von
Quellen.

Das nachfolgende Review reproduzierte fünf weitere Fehler, die von einer
uneinheitlichen Prüfung der Quell-IDs kamen. Ich habe Prüfungen der Identität
vom Anlegen bis zur Wiederherstellung ergänzt, Ablehnungsfälle für unsichere
Pfade und vollständige Fälle von Erkennung und Abfrage für Antworten 403, 404
und 406. Die Pause für verbotene Ressourcen bleibt wirksam, während andere
fällige Ressourcen weiter gelesen werden.

Die erweiterten Tests prüfen die Grenzen der Auswertung, fehlerhafte Inhalte,
die Zeiten der Profile, die Budgets der Erkennung, Teilausfälle, Wartezeiten
der Cloud und die Anmeldung. Sie richten die Integration außerdem über Home
Assistant mit zwei synthetischen Gateways ein und entladen sie, prüfen die
tatsächlichen Zustände und Registrierungseinträge und wiederholen die
Einrichtung, um den Erhalt von Identität und Anpassungen zu bestätigen.

Ein Test mit dem Recorder von Home Assistant im Arbeitsspeicher prüft die
tatsächlich aufsummierte Statistik: Die Zählerstände 100, 105 und 110 ergeben
eine Summe von 10, trotz eines dazwischenliegenden erklärten Fehlerkennwerts
und einer nicht verfügbaren Lesung. Ein anschließender Zählerstand von 3
ergibt über die normale Rücksetzungsbehandlung von Home Assistant eine Summe
von 13.

Die lokale Prüfung am 2026-10-21 bestand mit 1.460 Testfällen und 96,64 %
kombinierter Anweisungs- und Zweigabdeckung unter Python 3.14.2. Das sind 100
Fälle mehr als beim ursprünglichen PR, parametrisierte Varianten mitgezählt.
Das neue Modul für die Zählerbewertung hat 100 % Anweisungs- und
Zweigabdeckung. Ruff, die Formatprüfung und striktes Mypy bestanden. Die
vollständige Testreihe prüfte außerdem den reproduzierbaren Bau des Archivs
und den Import aus einer isolierten Installation des ZIPs.

CHLINDE hat bestätigt, dass die ursprüngliche Umsetzung den Zähler an der
betroffenen Anlage sichtbar machte. Die in beta.2 ergänzte Prüfung wies
später die Einheit dieser Anlage zurück, die aus einem einzelnen Leerzeichen
bestand. In
[PR #75](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/pull/75)
hat CHLINDE die Prüfung der Einheit korrigiert und bestätigt, dass der Zähler
an einer Buderus G125 BE ECO-21 wieder seinen Wert anzeigt. Danke, CHLINDE,
für die genaue Fehlerbeschreibung, die Korrektur, die Regressionstests und
den Test an der Anlage.

## Prüfung der Korrektur in Beta.4

Ich habe die Regressionstests erweitert, sodass sie beide Zählerformate über
das Einlesen, das Anlegen der Sensoren und die Diagnose prüfen. Sie decken
außerdem falsche Datentypen der Einheit ab, Leerzeichen in Verbindung mit
ungültigen Zahlen oder Fehlerkennwerten des Geräts, Wechsel zwischen gültigen
und ungültigen Einheiten, eine Antwort 404 und die Wiederherstellung, ohne
bestehende Entitäten zu ersetzen. Tests für Einrichtung und Neuladen prüfen
die tatsächlichen Zustände und Registrierungseinträge von Home Assistant mit
Leerzeichen-Einheiten und zwei synthetischen Gateways.

Die Korrektur der Einheit fügt keine Anfragen, Wiederholungen oder
Schreibvorgänge hinzu. Bestehende Budgets der Erkennung, Abfrageintervalle und
Pausen nach Ressourcenfehlern bleiben in Kraft. Die Tests unterscheiden eine
erfolgreiche Antwort mit unbrauchbarem Zählerstand (`unknown`) von einem
gescheiterten Lesen (`unavailable`); keiner der beiden Fälle veröffentlicht
eine künstliche Null.

Der Anlagentest von CHLINDE bestätigt den gemeldeten Zähler. Nicht jeden Fall
der Wiederherstellung und nicht mehrere Wärmeerzeuger habe ich an echten
Installationen geprüft. Die Testinhalte sind synthetisch. Die abschließenden
Ergebnisse der lokalen Prüfung stehen in der PR-Beschreibung; Prüfungen auf
GitHub gelten nur für den Commit, an dem sie tatsächlich liefen.
