# Lokaler Zugang für iCom-Gateways

iCom-Gateways (KM200, KM100, KM50, IP inside, MB LAN 2 und MB LANi, das
IVT/Bosch-IP-Modul) lassen sich neben der Cloud auch aus dem Heimnetz lesen.
Der lokale Zugang liest über die verschlüsselte Weboberfläche des Gateways auf
Port 80 und liefert Werte wie jeder andere lokale Zugang; er ersetzt die Cloud
nicht. Änderungen nehmen denselben Weg wie die Werte, und der andere Weg
übernimmt, wenn der erste sie nicht annehmen kann (siehe
[Schreiben](#schreiben)). Ohne Cloud-Konto lässt sich ein iCom-Gateway auch
allein einrichten; die Anlage wird dann vollständig vom Gateway gelesen
und darüber bedient. Englische Fassung: [icom-local-access.md](icom-local-access.md).

## Voraussetzungen

- Entweder ist das Gateway in dieser Integration über die Cloud-Verbindung
  eingerichtet (der lokale Zugang gehört dann zu dieser Anlage), oder es wird
  ohne Cloud-Konto eingerichtet (siehe [Ohne Cloud-Konto](#ohne-cloud-konto)).
- Das **Gateway-Passwort** vom Aufkleber auf dem Gerät (Bindestriche und
  Leerzeichen werden ignoriert) und das **private Passwort** (das persönliche
  Passwort des Gateways, 4 bis 16 Zeichen, Groß- und Kleinschreibung zählt):
  das, das du dafür beim Koppeln in der App oder in der alten Geräte-App des
  Gateways festgelegt hast (zum Beispiel MyDevice). Es ist nicht das Passwort
  deines App-Kontos (SingleKey ID oder MyBuderus-Konto). Wurde nie eines festgelegt
  oder wurde es zurückgesetzt, lässt sich der lokale Zugang nicht einrichten;
  der Dialog meldet dann, dass auf dem Gateway kein privates Passwort
  gespeichert ist. Es gibt zwei Wege, es festzulegen:
  1. Am besten in der alten Geräte-App, die nur lokal verbindet (zum Beispiel
     MyDevice, EasyRemote oder IVT Anywhere), mit dem Handy im selben WLAN wie
     das Gateway.
  2. In der aktuellen App (HomeCom Easy, MyBuderus): Hat das Gateway beim
     Koppeln kein privates Passwort gespeichert, fragt die App nach einem neuen.
     Das Koppeln in der Cloud-App setzt das Passwort aber nicht immer auf dem
     Gateway; meldet der Dialog weiter, dass keines gespeichert ist, lege es in
     der alten Geräte-App fest.

  Gib dann hier dasselbe ein. Wird ein Gateway zurückgesetzt, nachdem sein
  lokaler Zugang eingerichtet wurde, gibt es einen dritten Weg (siehe
  [Nach einem Zurücksetzen des Gateways](#nach-einem-zurücksetzen-des-gateways));
  sonst setzt die Integration dieses Passwort nie, und ein gesetztes ändert sie
  nie.
  Die häufigste Ursache für „ließ sich nicht entschlüsseln“ ist ein privates
  Passwort, das vom Passwort des Gateways abweicht: Bist du unsicher, welches
  das ist, lege es auf einem dieser Wege neu fest. Ein am Display des
  Heizgeräts eingegebenes Passwort beweist dazu nichts.
- Das private Passwort wird genau so verwendet, wie du es eingibst. Lässt sich
  die Antwort des Gateways damit nicht entschlüsseln, probiert die Einrichtung
  dieselbe Antwort auch ohne Leerzeichen am Anfang und Ende des Passworts (ohne
  weitere Anfrage); passt das, wird diese Form gespeichert. Das gilt auch, wenn
  die Adresse leer bleibt und das Gateway gesucht wird. Die Diagnose zeigt,
  welche Form gepasst hat (`private_password.variant`: `exact` oder `trimmed`).
- Die Adresse des Gateways im Heimnetz (IP-Adresse oder Hostname) oder keine:
  Dann wird das Gateway gesucht (siehe [Gateway finden](#gateway-finden)). Eine
  feste Adresse (Reservierung im Router) erspart dir eine erneute Einrichtung.

## Einrichten

1. Öffne die Integration, **Konfigurieren**, dann **Verbindungen**.
2. Wähle **Lokalen Zugang einrichten (iCom-Gateway)**.
3. Wähle die Anlage, falls mehrere in Frage kommen.
4. Gib Adresse, Gateway-Passwort und privates Passwort ein.

Die Einrichtung liest einmal die eigene Kennung des Gateways. Ist sie die
Gateway-Kennung, die die Cloud für diese Anlage kennt, wird das Gateway daran
erkannt. Leerzeichen, Trennzeichen, Zeilenumbrüche und Groß-/Kleinschreibung in
der Kennung zählen nicht, gespeichert wird sie ohne Leerzeichen. Ein falsches
Passwort wird gesondert genannt.

Wie die eigene Kennung eines Gateways mit der der Cloud zusammenhängt, ist nicht
für jedes Gateway bekannt. Meldet das Gateway deshalb keine brauchbare Kennung
(gar keine, eine leere oder einen Platzhalter wie -1) oder eine andere als die
der Cloud, vergleicht die Einrichtung, was das Gateway antwortet, mit dem, was
die Cloud gerade für dieselben Pfade gelesen hat: Firmware- und
Hardware-Version, Typ, Marke, Außentemperatur (innerhalb von 2 K, Cloud-Wert
höchstens 15 Minuten alt), Systemdruck und Anzahl der Starts. Stimmen mindestens
zwei Werte überein, mindestens einer davon ein Livewert (Temperatur, Druck oder
Starts), wird das Gateway an seinen Werten erkannt; spätere Prüfungen lesen dann
einen gespeicherten Versionswert statt der Kennung. Ändert sich dieser Wert
später (zum Beispiel nach einem Firmware-Update), entscheiden wieder die Werte
wie bei der Einrichtung; bestätigen sie das Gateway, wird der gespeicherte Wert
erneuert (der Zugang startet damit einmal neu). Nur ein eindeutiger
Widerspruch (andere Version, anderer Typ oder andere Marke oder ein weit
abweichender Livewert) stoppt die Einrichtung als anderes Gateway. Version,
Typ und Marke liest die Cloud nur, wenn sie die Geräte sucht (beim Start, beim
Neuladen oder bei einer erneuten Suche): Ein abweichender Wert gilt nur dann als
Widerspruch, wenn die Cloud ihn gelesen hat, nachdem das Gateway zuletzt lokal
erkannt wurde (bei der Einrichtung: in den letzten 15 Minuten); ein älterer Wert
bleibt außen vor. Stimmt zu
wenig überein (zum Beispiel, weil die Cloud noch keine aktuellen Werte hat), wird
der Zugang **unbestätigt** eingerichtet: Er liest das Gateway ohne
Kennungsprüfung, eine fehlende oder seltsame Kennung hält ihn also nie an. Auch
dann muss sich mindestens eine Antwort der Prüfung mit beiden Passwörtern
entschlüsseln lassen: Ist das noch bei keiner geschehen (kein Kennungspfad, kein
Wert verglichen), liest die Einrichtung einen Pfad, den jedes iCom-Gateway
beantwortet (die Firmware-Version, sonst das System- oder das
Heizkreisverzeichnis); eine Antwort, die sich zu lesbarem Text entschlüsseln
lässt, aber kein JSON-Objekt ist, zählt ebenfalls. Ein Gerät, das jede Anfrage
ablehnt (401, 403, 404), wird nie eingerichtet. Diese Pfade folgen der Regel
des Kennungspfads unten: Antworten sie stattdessen mit einem Serverfehler,
einer Zeitüberschreitung der Anfrage (HTTP 408), einer Überlastungsmeldung oder
einer leeren Antwort, ist das Gateway womöglich nur ausgelastet: Die
Einrichtung bittet, es später erneut zu versuchen, und speichert nichts. Eine
andere Ablehnung (etwa HTTP 400 oder 410) bittet, die Adresse zu prüfen; ein
späterer Pfad, der sich entschlüsseln lässt, richtet das Gateway trotzdem ein,
und ein ausgelasteter Pfad wiegt schwerer als eine Ablehnung. Das gilt auch, wenn schon der eigene
Kennungspfad des Gateways mit einem Serverfehler, einer Zeitüberschreitung der
Anfrage (HTTP 408) oder einer leeren Antwort antwortet; lehnt er die Anfrage
anders ab, bittet die Einrichtung, die Adresse zu prüfen. Antwortet er mit
lesbarem Text, der kein JSON-Objekt ist, zählt das
wie ein Gateway ohne Kennung. Der
verwendete Weg steht in der Diagnose (`identity_method`: `uuid`, `values`
oder `unverified`), zusammen damit, was das Gateway als Kennung gemeldet hat
(nur Art, Länge und ob sie nur Ziffern, Hex-Ziffern oder andere Zeichen enthält,
nie ein Zeichen der Kennung), und wie viele Werte übereinstimmten (`setup_check`). Adresse oder
Passwörter änderst du später, indem du den Zugang unter **Verbindungen** öffnest
und **iCom-Zugangsdaten ändern** wählst.

Die lokalen Werte sind nach der Einrichtung **eingeschaltet**: Die vorhandenen
Entitäten zeigen den aktuellen lokalen Wert eines Werts, den beide Zugänge
liefern, und Änderungen gehen zuerst über den lokalen Zugang, solange er bereit
ist (siehe [Schreiben](#schreiben)). Ohne bereiten lokalen Zugang bleibt
die Cloud zuerst. Willst du die Cloud-Werte behalten, schalte unter dem Zugang
**Lokale Werte für vorhandene Entitäten** aus; eine gespeicherte Wahl
bleibt. Ein mit einer früheren Version eingerichteter iCom-Zugang, bei dem
keine Wahl gespeichert wurde, verwendet seine lokalen Werte ebenfalls. Ohne
nutzbare Cloud werden lokale Werte trotzdem verwendet (siehe
[Quellenwahl](source-selection.de.md)).

## Was gelesen wird

Neben einer Cloud-Verbindung nur die Werte des [Paarkatalogs](observation-pairs.md): dieselben Pfade, die auch die
Cloud für Außentemperatur, Kreis- und Warmwasserstatus, Sollwerte, Modulation,
Flamme, Druck, Vor- und Rücklauftemperatur sowie Energie- und Betriebszähler
bietet. Die Kreise (Heizkreise, Warmwasserkreise, Wärmeerzeuger) stammen aus den
Verzeichnissen des Gateways. Ein Pfad, den das Gateway nicht anbietet, wird erst
nach einer Woche wieder abgefragt; einer, der vorher einen Wert geliefert hat,
fehlt nur vorübergehend und wird viel früher wieder gefragt (siehe
[Schonender Zugriff](#schonender-zugriff)). Der lokale Zugang legt keine eigene Entität an
und liest keine Zeitprogramme, Urlaubseinstellungen oder
Aufzeichnungen (abgesehen von der Bestandsaufnahme unten, die nur festhält, wie
das Gateway antwortet). Er liest auch die Störungsliste des Gateways (siehe
[Störungen](#störungen)).

Ein lokal gelesener Wert ersetzt den Cloud-Wert nur, wenn Typ und Einheit mit
dem der Cloud übereinstimmen, und nur bei Werten, die der Paarkatalog aufführt.

**Werte, die die Cloud sperrt (#157):** manche iCom-Gateways liefern lokal
Werte, die die Cloud sperrt (403) oder nie erreicht, weil sie unter einem
gesperrten Verzeichnis liegen. Eine feste Liste geprüfter Werte
(Pumpenmodulation eines Heizkreises, Vorlauftemperatur und -Solltemperatur des
Wärmeerzeugers, Temperatur der hydraulischen Weiche, Kreisstatus,
Betriebszeiten, Wasserdurchfluss und einige deaktivierte technische Werte, siehe
[Entitäten](entities.md)) liest der lokale Zugang selbst, aber nur, solange die
letzte Erkennung der Cloud sie mit 403 oder 404 abgelehnt oder nie erreicht hat;
Betriebszeiten und die Verbrauchserfassung fragt die Integration zuerst bei der
Cloud an. Der Wert speist die Entität, die der Cloud-Wert hätte (dieselbe
eindeutige ID, derselbe Name, dieselben Regeln): liefert die Cloud den Wert
später, führt sie diese Entität fort, und der lokale Zugang liest ihn nicht
mehr. Nur in diesem Fall legt ein iCom-Zugang Entitäten an. Die Abfragen laufen
in den eigenen Runden des Zugangs: Messwerte alle zwei Minuten, Texte,
Betriebszeiten, Energiewerte in kWh und Einstellungen (etwa die
Nennleistungen) alle fünf Minuten, standardmäßig deaktivierte Werte alle 15
Minuten. Sobald Home Assistant die Entitäten eines Werts kennt, entscheidet
ihre Benutzung: Einen Wert, den eine aktivierte Entität zeigt, liest der
Zugang im Takt seiner Art, auch einen standardmäßig deaktivierten, den du
aktiviert hast; einen Wert, den nur deaktivierte Entitäten zeigen, alle 15
Minuten. Einen Wert, den ein berechneter Wert nutzt (etwa die Pumpenmodulation
eines Heizkreises für dessen Aktivität), liest er im Takt seiner Art, auch wenn
seine eigene Entität deaktiviert ist, und die Berechnung nimmt keine Antwort,
die älter als drei dieser Takte ist. Das Aktivieren oder Deaktivieren einer
Entität ändert das innerhalb einer Minute, ohne Neustart; einen Wert, den kein
berechneter Wert mehr nutzt, liest er dann wieder im Takt seiner eigenen
Entität. Alle 15 Minuten liest er außerdem Fachmannzugang,
Fachmann-Schreibzugriff und Freigabe der Protokollierung des Gateways
(`/gateway/instAccess`, `/gateway/instWriteAccess`,
`/gateway/logging/userAcceptance`; aktivierte Diagnosesensoren mit an oder aus,
jeder andere Wert wie gemeldet, nur angezeigt,
`/gateway` wird nie geschrieben) und den Urlaubszustand, den jeder Heiz- und
Warmwasserkreis meldet (`…/holidayMode/activated`, der deaktivierte
Binärsensor *Urlaub aktiv (laut Gerät)*). Einen Wert, den auch das Gateway ablehnt, fragt der Zugang erst wieder
ab, wenn die nächste Bestandsaufnahme des Baums ihn beantwortet; einen, den es
vorher beantwortet hat, fragt er nach 5 und 15 Minuten und danach stündlich
wieder ab (#166). Diagnose: `local_supplements` (Pfad, Takt, Zustand, Code,
Alter und `display`: warum die Entität keinen Wert zeigt, etwa `negative`,
`null` oder `off_marker`, mit `device_code`, dem Namen des Fehlereintrags wie
`open`; nie ein Wert). Erwartet, mit Werten auf einer echten Anlage noch
ungetestet.

**Benannte Werte (#166):** Diese Werte haben Namen, Einheiten und die Regeln
oben (Platzhalter, plausibler Bereich, Zustandsliste); Entitäten, die vorher
ohne Namen für sie angelegt wurden, behalten eindeutige ID und Entitäts-ID.
Aktiv: die Vorlauf-Solltemperatur eines Heizkreises
(`/heatingCircuits/<hc>/supplyTemperatureSetpoint`), die zweite
Warmwassertemperatur, die aktuelle Leistung des Wärmeerzeugers (gesamt,
Heizen, Warmwasser) und seine Abgastemperatur. Deaktiviert, mit unklarer
Bedeutung und nach dem Pfad benannt: der Brennerleistung-Sollwert, der
Gas-Luft-Druck (Pa) und die Einstellungen des Energie-Monitorings (Tankstände,
Korrekturfaktor, Startzeit). Die Zustände `off_heat` und `off_cool` der
Solltemperatur (Kreis ausgeschaltet) zeigen unbekannt mit
`reported_state: off`. Sie gehören zur selben Liste: liefert die Cloud sie,
ist der Cloud-Wert die Entität; sperrt sie sie, liest der lokale Zugang sie
wie oben. Siehe [Entitäten](entities.md).

Bei einer Anlage ohne Cloud-Konto wird stattdessen der ganze Baum gelesen (siehe
[Ohne Cloud-Konto](#ohne-cloud-konto)).

**Bestandsaufnahme des Baums für die Diagnose:** mit und ohne Cloud-Konto nimmt
der lokale Zugang etwa zehn Minuten nach dem ersten Erkennen des Gateways und
danach alle 24 Stunden den Baum des Gateways auf. Er liest die Verzeichnisse
unter `/heatSources`, `/heatingCircuits`, `/dhwCircuits`, `/solarCircuits`,
`/system`, `/gateway`, `/application`, `/gservice-tariff`, `/devices` und
`/systemStates` (die üblichen iCom-Wurzeln; auch ein 404 ist eine Antwort),
jeden Pfad, den sie nennen, einige Pfade, die manche
Wärmepumpen beantworten, ohne sie aufzuführen (etwa
`/heatSources/sensors/compressorTemp`, `/heatSources/systemPressure` oder je
Heizkreis `pumpModulation`), die Werte, die der Zugang für die Cloud liest
(oben), und die Pfade, die die Cloud mit 403 ablehnte; von `/recordings` nur die
Namen der ersten Ebene. Ein Pfad, der vor dem Verzeichnis gelesen wird, das ihn
nennt, gilt ebenfalls als `listed`. Je Pfad hält er nur das Ergebnis fest (`ok`,
`http_403`, `http_404` oder einen anderen Code), den Typ, die Einheit und ob er
beschreibbar ist, nie einen Wert; von `/heatSources/{hs}/info` und
`/heatSources/delayTimer` außerdem die Feldnamen der Einträge und wie viele
Einträge welcher Art es gibt (`entry_structure`). Die Bestandsaufnahme legt keine Entität an,
ändert keinen Wert und zeigt keine Reparaturmeldung; sie steht nur in den
Diagnosedaten des Eintrags (`tree_inventory`, siehe
[Diagnose](diagnostics.md#icom-local-access)). Sie nutzt denselben Client,
denselben Abstand und dieselbe Reihenfolge wie die übrigen Abfragen und liest
nur, solange keine eigene Abfrage des Zugangs fällig ist und, ohne Cloud-Konto,
die Ansicht der Anlage seit zehn Sekunden nichts gelesen hat. Sie liest
höchstens 400 Pfade und sechs Pfadebenen tief und endet vorzeitig beim ersten
Verbindungsfehler, nach drei unbrauchbaren Antworten in Folge oder mit jeder
Pause des Zugangs (eine Überlastantwort pausiert den Zugang wie gewohnt); die
nächste folgt zu ihrem nächsten Termin.

## Schonender Zugriff

Diese Gateways sind langsam, und mehrere Berichte besagen, dass sie nach Tagen
häufiger Anfragen nicht mehr antworten, bis ihre Stromversorgung unterbrochen
wird. Der lokale Zugang

- sendet immer nur eine Anfrage und lässt danach mindestens eine Sekunde Pause;
  das gilt auch, während die Integration neu lädt oder ein Dialog die Adresse
  des Gateways prüft: jede Anfrage an dieselbe Adresse wartet, bis sie an der
  Reihe ist;
- liest Livewerte frühestens alle zwei Minuten, Einstellungen und Energiewerte
  alle fünf, Zähler und Firmware alle 15, beschreibende Werte stündlich und
  Kennungen täglich (die **lokale Abfragefrequenz** des Zugangs kann das nur
  verlangsamen; Werte unter zwei Minuten gelten als zwei Minuten). Er liest
  dauernd, damit die Werte für Automationen und den Verlauf da sind; die App
  MyDevice liest alle 15 Sekunden, aber nur, solange ihre Startseite
  angezeigt wird;
- fragt einen Pfad, der mit 404 oder 403 antwortet, eine Woche lang nicht mehr
  ab, aber nur, wenn er nie einen Wert geliefert hat. Ein Pfad, der seit dem
  Start einen Wert geliefert hat (oder den die Bestandsaufnahme des Baums
  beantwortet hat) und dann mit 404 oder 403 antwortet, fehlt nur vorübergehend
  (#166; solche Gateways können für einen vorhandenen Pfad 404 antworten, wenn
  sie ausgelastet sind oder starten): Er wird nach 5 und 15 Minuten und danach
  stündlich wieder gefragt, bis er antwortet. Sein letzter Wert bleibt, bis er
  abläuft (drei Zeiträume), dann ist die Entität nicht verfügbar; sobald das
  Gateway wieder antwortet, ist der Wert sofort zurück. Ein Kreisverzeichnis,
  das Kreise aufgeführt hat und mit 404 oder 403 antwortet, behält seine Kreise
  auf dieselbe Weise. Diagnose: `transient_not_found` je Pfad; eine unbrauchbare
  Antwort des Pfads beendet das, eine gescheiterte Anfrage (etwa eine
  Zeitüberschreitung) behält es;
- wertet einen Pfad, den das Gateway unbrauchbar beantwortet (ein Serverfehler,
  eine leere Antwort, ein Text, der kein JSON-Objekt ist, etwa null, eine
  Zahl, eine Liste oder ein abgeschnittener Text, oder einer, der mehr als 64
  Ebenen tief verschachtelt ist), als Fehler nur dieses Pfads: Die anderen Werte
  werden weiter gelesen, der Pfad wird nach einer Minute wieder gefragt. Erst
  sechs solche Antworten in Folge, ohne eine brauchbare dazwischen, pausieren
  den Zugang;
- pausiert alles Lesen nach zwei fehlgeschlagenen Anfragen in Folge (keine
  Antwort innerhalb von 10 Sekunden, keine Verbindung, eine Antwort, die kein
  verschlüsselter Text ist): zuerst
  eine Minute, dann zwei, fünf, zehn, zwanzig und zuletzt dreißig Minuten, solange
  die Fehler andauern. Eine Überlastungsantwort (429, 503) pausiert mindestens so
  lange wie ihr Retry-After. Ein wieder funktionierender Wert beendet die Folge;
- behält die Werte eines bestätigten Zugangs während der ersten Pause, nimmt sie
  aber nach drei verpassten Zeiträumen oder ab der zweiten Pause zurück;
- hält ganz an, ohne weitere Anfragen, wenn sich zwei Antworten hintereinander
  nicht entschlüsseln lassen (falsches oder geändertes Passwort; eine einzelne,
  auch direkt nach einem Neustart, wird erst nach einer Minute noch einmal
  angesehen). Der Zugang zeigt dann „Anmeldung nötig“ oder „nicht erreichbar“,
  bis du die Daten neu eingibst; eine Antwort, die sich zu lesbarem Text
  entschlüsseln lässt, zählt dabei nicht mit, auch wenn sie kein JSON-Objekt
  ist;
- beurteilt ein Gateway, das an seiner eigenen Kennung erkannt wurde und später
  keine Kennung, eine Kennung ohne Aussage (leer, ein Platzhalter wie -1 oder
  lesbarer Text, der kein JSON-Objekt ist)
  oder eine andere Kennung meldet, und eines, das an einem gespeicherten
  Versionswert erkannt wurde und später keinen oder einen anderen meldet (zum
  Beispiel nach einem Firmware-Update), wie bei der Einrichtung an seinen Werten:
  Nur ein eindeutiger Widerspruch pausiert den Zugang (seine Werte werden
  zurückgenommen, nach der Pause wird erneut geprüft); sonst liest er weiter,
  bestätigt durch die Werte oder unbestätigt. Ein Firmware-Update hält den
  Zugang also nie an. Die letzte solche Prüfung steht
  in der Diagnose (`identity_check`); ein unbestätigter Zugang prüft gar keine
  Kennung;
- bestätigt das Gateway bei jeder Prüfung nur mit einer Antwort dieser Prüfung,
  die sich mit beiden Passwörtern entschlüsseln lässt; ein Gateway ohne
  Kennungspfad wird dafür nach einem Pfad gefragt, den jedes iCom-Gateway
  beantwortet. Lässt sich keine entschlüsseln und lehnt jeder dieser Pfade die
  Anfrage ab (401, 403, 404), etwa weil ein anderes Gerät die Adresse des
  Gateways bekommen hat, werden die Werte zurückgenommen, und der Zugang
  pausiert, als würde das Gateway nicht antworten; damit startet auch die Suche
  danach (siehe [Gateway finden](#gateway-finden)). Was dieses Gerät abgelehnt
  hat, zählt nicht für das Gateway: Sobald das Gateway an seiner Adresse
  wieder antwortet, werden seine Pfade und Kreise sofort wieder gelesen,
  ebenso die Werte, die der Zugang für die Cloud liest (nicht erst nach der
  nächsten Bestandsaufnahme).
  Antwortet ein Pfad stattdessen mit einem Serverfehler oder einer leeren
  Antwort, ist das Gateway womöglich nur ausgelastet: Der Zugang pausiert mit
  dem Grund `identity_unavailable`, behält seine Werte über eine erste Pause
  und sucht keine andere Adresse. Die Diagnose vermerkt das
  (`identity_check.answer_decrypted`);
- pausiert ebenso, wenn das Gerät unter der Adresse die Prüfung anders ablehnt
  (etwa mit HTTP 400 oder 410 am Kennungspfad oder, ohne ihn, an diesen
  Pfaden), und versucht es nach der Pause erneut. Enden drei Prüfungen
  hintereinander so (etwa drei Minuten nach der ersten Ablehnung), meldet ein
  Reparaturhinweis, dass das iCom-Gateway unter seiner Adresse nicht wie
  erwartet antwortet, nennt die Adresse und verweist auf **iCom-Zugangsdaten
  ändern**. Jedes andere Ergebnis einer Prüfung (Gateway erkannt, ausgelastet,
  fehlender Pfad) beginnt die Zählung neu. Der Hinweis verschwindet, sobald das
  Gateway wieder erkannt ist, wenn der Eintrag entladen oder entfernt wird und
  wenn der Zugang neue Daten bekommt; über einen Neustart von Home Assistant
  bleibt er nicht erhalten, dort entscheiden die Prüfungen nach dem Start neu.
  Eine Cloud-Verbindung derselben Anlage liest wie bisher weiter;
- stellt keine Anfragen, solange weder eine Cloud-Verbindung das System
  versorgt noch das System aus seinen lokalen Lesungen angezeigt wird, und macht
  von selbst weiter, sobald eines davon wieder zutrifft;
- prüft die Kennung des Gateways jede Stunde und nach jeder Pause erneut.

Antwortet das Gateway gar nicht mehr, schalte den Zugang unter **Verbindungen**
aus, unterbrich kurz die Stromversorgung des Gateways und schalte den Zugang
wieder ein.

## Ohne Cloud-Konto

Wähle beim Hinzufügen der
Integration **Nur lokaler Zugang**, dann **iCom-Gateway**, und gib die Adresse
des Gateways (oder lass sie leer, um zu suchen, siehe unten), seine
**Gateway-ID** vom Aufkleber und beide Passwörter ein. Es wird kein Cloud-Konto
verwendet und nichts bei der Cloud abgefragt. Das Gateway wird allein an seinen
Antworten erkannt: Sie müssen sich mit beiden Passwörtern entschlüsseln lassen
(bietet das Gateway seinen Kennungspfad nicht an, wird dafür ein anderer Pfad
gelesen, den jedes iCom-Gateway beantwortet; ein Gerät, das jede Anfrage
ablehnt, wird nicht eingerichtet). Meldet das Gateway eine brauchbare eigene Kennung, muss es die eingegebene sein,
sonst wird nichts gespeichert; meldet es keine, wird die eingegebene ID
übernommen (`identity_method: entered` in der Diagnose). Ein bereits
eingerichtetes Gateway wird nicht ein zweites Mal hinzugefügt. Adresse oder
Passwörter änderst du später, zum Beispiel nachdem das private Passwort in der
App neu festgelegt wurde, indem du den Zugang unter **Verbindungen** öffnest und
**iCom-Zugangsdaten ändern** wählst: Die neuen Daten werden nach derselben Regel
geprüft, und nur Adresse und Passwörter werden ersetzt; die Anlage, ihre
Gateway-ID und ihre Entitäten bleiben.

Die Anlage bekommt dann dieselben Geräte und Entitäten wie mit einem
Cloud-Zugang, mit denselben Namen und IDs, sodass ein später hinzugefügter
Cloud-Zugang sie fortführt. Wird der Cloud-Zugang später hinzugefügt
(**Cloud-Zugang verbinden** in den Optionen des Eintrags), kommt die Anlage
dazu, nachdem ihre Werte über den laufenden iCom-Zugang mit denen der Cloud
verglichen wurden; nur ein eindeutiger Widerspruch führt zur Ablehnung (siehe
[Cloud später hinzufügen](source-selection.de.md#die-cloud-später-hinzufügen)). Die
Integration lässt ihre normale Erkennung und Abfrage über den lokalen Zugang auf
den eigenen Baum des Gateways laufen: immer nur eine Anfrage, mit der Pause, den
Pausen und dem Anhalten aus [Schonender Zugriff](#schonender-zugriff); der
Zugang selbst liest dann nur noch die Kennung des Gateways. Die Werte folgen dem
cloudschonenden Abfrageprofil (Livewerte alle zwei Minuten, Einstellungen und
Bedienelemente alle zehn Minuten, langsamere Werte alle 30 Minuten oder
stündlich), denselben Takten, mit denen auch der Cloud-Zugang ein iCom-Gateway
standardmäßig abfragt. Die erste Erkennung liest den Baum Pfad für Pfad und kann
einige Minuten dauern; die Entitäten erscheinen nach und nach. Solange der Baum
erkannt wird, kann eine Änderung als belegt abgelehnt werden; versuche es später
erneut. Bei den regelmäßigen Abfragen hat eine Änderung zwischen zwei Lesungen
Vorrang. Störungen kommen aus der eigenen Liste des Gateways, nach denselben
Regeln wie mit der Cloud. Einen einzelnen Pfad, den das Gateway ablehnt (403,
404), pausiert die Abfrage wie bei der Cloud; lehnt das Gateway dagegen jede
Lesung einer Anfrage ab, darunter eine, die es vorher beantwortet hat (etwa weil
ein anderes Gerät seine Adresse bekommen hat oder das Gateway eine Zeit lang
alles ablehnt), scheitert der Zyklus wie einer ohne Antwort: Die letzten Werte
bleiben innerhalb ihrer Grenze angezeigt, keine Lesung wird für einen Tag
pausiert, und die Werte kommen zurück, sobald das Gateway wieder normal
antwortet. Es fehlt, was nur die Cloud bietet: Aufzeichnungen (Energieverlauf),
die Liste der Firmware-Updates, die optimierten Tarifstunden einer Wärmepumpe
und die Anfragezähler der Cloud. Wird die Cloud-Verbindung einer Anlage mit
iCom-Zugang entfernt oder ausgeschaltet (#166), läuft die Anlage auf dieselbe
Weise unter denselben Entitäten weiter. Ausgeschaltet bleibt die Anmeldung
gespeichert: Wird die Cloud-Verbindung wieder eingeschaltet, liest der lokale
Zugang die Anlage weiter, bis die Cloud ihre ersten Werte geliefert hat; dann
übernimmt die Cloud dieselben Entitäten. Ist die Cloud in diesem Moment gestört
oder nur langsam, dauert das so lange wie nötig: Der Zugang zeigt *nicht
erreichbar*, solange die Cloud gestört ist, die Entitäten behalten ihre lokalen
Werte, und die Störungsanzeige bleibt so, wie sie beim Einschalten war. Eine
Störung, die in der Zwischenzeit auftritt, meldet die Cloud, wenn sie übernimmt,
und nicht zusätzlich die lokale Ansicht; eine, die während der Störung auftritt
und wieder endet, wird nicht gemeldet.

**Warum eine Entität keinen Wert zeigt:** Die Diagnose des Eintrags
nennt jede Entität einer solchen Anlage, die nicht verfügbar oder unbekannt
ist, unter `views_without_cloud` (`entities_without_value`): den maskierten
Pfad ihres Werts und einen festen Grund, etwa `forbidden` oder `not_found`,
wenn das Gateway den Wert ablehnt (403, 404), `timeout` oder den Code der
Regeln der Entität für die letzte Antwort, zum Beispiel `error_marker` mit
`device_code` `open` für einen nicht angeschlossenen Fühler. Jeder Wert des
Gateways hat dieselben Angaben `display` und `device_code` in seiner
Fähigkeit (`capabilities`). Nie ein Wert. Nur mit simulierten Antworten
getestet.

**Lokale Bedienung.** Die Anlage bekommt die Bedienelemente einer
Cloud-Anlage (Heizkreis, Warmwasser, Zahlen, Auswahlen und Schalter), und jede
Änderung nimmt den lokalen Weg aus [Schreiben](#schreiben): direkt vorher
gelesen, einmal gesendet, erst erledigt, wenn eine spätere Lesung den neuen
Wert zeigt. Wie ihre Werte gehen auch ihre Änderungen nur über den lokalen
Zugang; es gibt keine Cloud, die übernehmen könnte. **Anlage bedienen** in den
Optionen der Integration bietet dieselben Bedienelemente; solange der lokale
Zugang keine Änderung annehmen kann (er startet, pausiert oder braucht neue
Passwörter), sagt der Dialog das, auch wenn das erst bei offenem Dialog
eintritt; dann wird nichts gesendet. Urlaubszeiten, Zeitprogramme und die eigenen
Einstellungen des Gateways werden nicht geschrieben; die Dialoge für
Urlaubszeiten und Zeitprogramme sagen, dass sie den Cloud-Zugang brauchen. Der
Urlaubskalender einer solchen Anlage zeigt die Urlaube des Gateways, bietet aber
keine Änderung an; eine trotzdem verlangte Änderung (etwa mit der
Kalender-Aktion) wird vor jeder Anfrage mit derselben Meldung abgelehnt. Eine
solche Anlage hat
keine Wahl **Lokale Werte für vorhandene Entitäten**: Ihre Werte und
Änderungen nehmen immer den lokalen Zugang.

## Schreiben

Eine Änderung nimmt denselben Weg wie die Werte:

- Ist **Lokale Werte für vorhandene Entitäten** eingeschaltet (Standard bei
  einem iCom-Zugang) und der lokale Zugang bereit (läuft, Gateway erkannt, keine Pause, keine neuen
  Passwörter nötig), geht eine Änderung zuerst über den lokalen Zugang, sonst
  zuerst über die Cloud.
- Ist die Cloud beim Ändern schon bekannt nicht nutzbar (pausiert, im Limit,
  wartet auf eine neue Anmeldung, gestoppt oder im letzten Zyklus ohne Antwort,
  auch über Stunden), geht die Änderung direkt über den lokalen Zugang; die
  Cloud wird nicht versucht.
- Eine Anlage ohne Cloud-Konto schreibt nur über den lokalen Zugang.

**Der andere Weg übernimmt.** Kann der erste Weg eine Änderung nicht annehmen,
übernimmt der andere, höchstens einmal je Änderung und nur, wenn auf dem ersten
Weg sicher nichts angekommen sein kann: Die Verbindung kam nicht zustande, die
Änderung wurde vor dem Senden abgelehnt (lokaler Zugang pausiert oder noch
nicht erkannt, Cloud-Anmeldung gescheitert), oder sie wurde eindeutig
abgelehnt (HTTP 4xx wie 403, 404, 405 oder 412, ein Limit oder eine
abgelehnte Anmeldung; nicht 408 oder 499). Der andere Weg liest die Einstellung
selbst neu, prüft sie neu und sendet die Änderung einmal; zeigt die Einstellung
schon den neuen Wert, wird nichts gesendet. Eine Änderung, die die Einstellung
selbst nicht zulässt (nicht beschreibbar, außerhalb der Grenzen, ein
geänderter Modus), wird auf dem ersten Weg abgelehnt und nie auf dem anderen
versucht.

**Nie doppelt gesendet.** Ist der Ausgang einer Änderung offen (keine Antwort
nach dem Senden, Verbindung nach dem Senden abgebrochen, ein Serverfehler),
wird sie nie über den anderen Weg gesendet; nur das Zurücklesen auf demselben
Weg entscheidet, ob sie übernommen wurde. Eine Änderung wechselt nie hin und
her zwischen den Wegen.

**Längerer Cloud-Ausfall.** Antwortet die Cloud seit zwei Minuten nicht (ein
einzelner fehlgeschlagener Zyklus reicht nicht), wartet sie auf eine neue
Anmeldung, ist sie gestoppt oder nach einem Limit pausiert, und ist der lokale
Zugang bereit, liest die Integration jede beschreibbare Einstellung und die übrigen Werte der Heiz- und
Warmwasserkreise über den lokalen Zugang, außer denen, die der Zugang ohnehin
liest; eine Anfrage nach der anderen und zwei Minuten Ruhe nach jedem
Durchlauf. Jede Lesung zählt, sobald sie da ist, und bleibt länger als zwei
Durchläufe gültig, sodass ein langsames Gateway mit vielen Werten keine Lücke
hinterlässt. Eine fehlgeschlagene Lesung zählt für die Pausen des Zugangs, zwei
in Folge beenden den Durchlauf. So bleiben die Bedienelemente nutzbar:
Heizkreis, Warmwasser, Zahlen, Auswahlen und Schalter nehmen Änderungen über
den lokalen Zugang an, auch über Stunden. Eine Änderung am Heizkreis, die die
Tarifoptimierung sperrt, wird auch auf dem lokalen Weg abgelehnt; meldet das
Gateway die Optimierung lokal nicht, entscheidet ihre letzte Cloud-Lesung. Sind
beide Wege nicht verfügbar, erscheinen die Bedienelemente als nicht verfügbar,
und eine Änderung wird ohne Anfrage mit dem Grund der Cloud abgelehnt.
Antwortet die Cloud wieder, entscheiden wieder ihre Werte.

Eine Änderung über den lokalen Zugang wird direkt vorher vom Gateway gelesen,
gegen das geprüft, was das Gateway dafür meldet (beschreibbar, Optionen,
Grenzen), einmal über das Heimnetz gesendet und erst als erledigt gemeldet,
wenn eine spätere Lesung den neuen Wert zeigt. Ihre Lesungen gehen wie die
Änderung selbst vor die wartenden Lesungen des Zugangs, und die Zeit, die sie
für ihre Anfrage einplant, richtet sich nach den Grenzen des Gateways (eine
laufende Lesung, die Pause und zehn Sekunden für die Anfrage), nicht nach denen
der Cloud. Eine Ablehnung des Gateways wird
als Ablehnung gezeigt; eine ausbleibende Antwort wird durch Lesen entschieden,
nie durch erneutes Senden. Die Anfragen einer Änderung zählen wie die eigenen
Lesungen des Zugangs für seine Pausen: Antwortet das Gateway während einer
Änderung nicht mehr, pausiert der Zugang, und die übrigen Rücklesungen werden
nicht gesendet (die Änderung bleibt dann unbestätigt); sobald eine Pause fällig
ist, geht keine Änderung mehr über den lokalen Zugang. Urlaubszeiten (auch der Urlaub eines Heizkreises an
einem CAN-Bus), Zeitprogramme und die Aktion **Gateway-Uhr stellen** gehen immer
über die Cloud, auch solange die Cloud nicht antwortet (sie werden dann
abgelehnt); ohne Cloud-Zugang werden sie nicht geschrieben, und die beiden
Aktionen für Gateway-Uhr und CAN-Urlaub melden, dass sie ein Cloud-Konto
brauchen (bei ausgeschaltetem Cloud-Zugang: dass er eingeschaltet werden
muss). Die eigenen
Einstellungen des Gateways (Passwörter, Firmware, Netzwerk, Uhr) werden nie über
den lokalen Zugang geschrieben; die einzige Ausnahme ist ein neues privates
Passwort an einem zurückgesetzten Gateway, und nur über seine Reparatur (siehe
[Nach einem Zurücksetzen des Gateways](#nach-einem-zurücksetzen-des-gateways)). Die Diagnose zählt die lokalen Schreibvorgänge
(gesendet, bestätigt, nicht bestätigt, abgelehnt), den ersten Weg jeder
Änderung und warum er gewählt wurde, jede Änderung, die der andere Weg
übernahm (nach Richtung und Grund), die lokalen Lesungen der Bedienelemente
während eines Cloud-Ausfalls sowie Wege und Gründe der letzten zehn
Änderungen; nie einen Wert, Pfad, eine Adresse oder Kennung.

## Nach einem Zurücksetzen des Gateways

Antwortet das Gateway eines schon eingerichteten Zugangs wie eines, dessen
privates Passwort zurückgesetzt wurde (zum Beispiel nach einem Zurücksetzen am
Systemregler), hält der lokale Zugang an, und Home Assistant zeigt die
Reparatur **Neues privates Passwort am iCom-Gateway setzen**. Darin gibst du
zweimal ein neues privates Passwort ein: 4 bis 16 Zeichen (Buchstaben, Ziffern
und übliche Sonderzeichen, keine Umlaute); Groß- und Kleinschreibung zählt.

- Unmittelbar vor dem Senden wird das Gateway noch einmal mit dem Schlüssel
  des zurückgesetzten Zustands gelesen. Gesendet wird nur, wenn sich diese
  Antwort entschlüsseln lässt; ein gesetztes privates Passwort wird also nie
  geändert.
- Das neue Passwort wird einmal gesendet (`PUT /gateway/userpassword`,
  verschlüsselt mit dem Schlüssel des zurückgesetzten Zustands) und nie von
  selbst wiederholt. Ein Lesen mit dem neuen Passwort bestätigt es; erst
  danach wird es für den lokalen Zugang gespeichert, der damit neu startet.
- Lehnt das Gateway es ab, antwortet es nicht oder bestätigt das Lesen es
  nicht, sagt die Reparatur das, und nichts wird gespeichert. Eine verlorene
  Antwort kann das Passwort trotzdem gesetzt haben: Führe den Verbindungstest
  aus oder trage das neue Passwort über „iCom-Zugangsdaten ändern“ ein.
- Die Reparatur bleibt über einen Neustart von Home Assistant nicht erhalten;
  sie kommt wieder, wenn der Zugang den zurückgesetzten Zustand erneut sieht.
  Ein falsches privates Passwort (kein Zurücksetzen) ergibt keine solche
  Reparatur.
- Andere Apps, die das Gateway lokal nutzen, brauchen dann ebenfalls das neue
  Passwort.

Das folgt dem Protokoll des Gateways; an jedem Gateway erprobt ist es noch
nicht.

## Gateway finden

Lässt du bei der Einrichtung
die Adresse leer, sucht die Integration das Gateway im Heimnetz: Jedes Gerät,
das eine Weboberfläche unter einer privaten oder Link-Local-IPv4-Adresse
ankündigt (mDNS), bekommt eine Anfrage ohne Daten nach der eigenen Kennung des
Gateways (eine öffentliche, Loopback- oder andere besondere Adresse wird nie
angefragt). Ein Gerät, das antwortet, dass dieser Pfad
fehlt oder gesperrt ist, bekommt bis zu drei weitere nach Pfaden, die jedes
iCom-Gateway beantwortet; so wird auch ein Gateway ohne eigenen Kennungspfad
gefunden. Nur ein Gerät, dessen Antwort sich mit beiden Passwörtern
entschlüsseln lässt, zählt (auch eine Antwort, die sich zu lesbarem Text ohne
JSON-Objekt entschlüsseln lässt); meldet es seine eigene Kennung, muss es die des
Gateways sein. Eine Antwort, die sich nicht entschlüsseln lässt, wird ohne
weitere Anfrage noch mit dem privaten Passwort ohne Leerzeichen am Anfang und
Ende und mit einem leeren geprüft: Antwortet ein Gateway nur zum leeren, ist
kein privates Passwort gespeichert, und die Einrichtung sagt das statt „kein
Gateway hat geantwortet“. Ein Treffer wird übernommen; mehrere werden aufgelistet, damit du die
richtige Adresse eingeben kannst. Solange ein laufender Zugang pausiert, weil
sein Gateway nicht antwortet, läuft dieselbe Suche (höchstens acht Prüfungen
in zehn Minuten, jede Adresse höchstens einmal in fünf Minuten). Die Suche der
Einrichtung endet insgesamt nach etwa einer halben Minute, damit der Dialog
antwortet, bevor ein Proxy vor Home Assistant die Anfrage beendet; die Suche
eines pausierten Zugangs prüft Geräte höchstens eine Minute lang. Scheitert das
mDNS von Home Assistant, endet die Suche, und die Einrichtung meldet dann, dass
kein Gateway geantwortet hat. Nach einer gescheiterten Prüfung bieten die
Formulare der Einrichtung die eingegebenen Passwörter erneut an (nur in dieser
Antwort, gespeichert wird nichts).
Antwortet das Gateway unter einer anderen Adresse, bietet ein Reparaturhinweis sie an;
gespeichert wird sie erst, wenn du bestätigst und das Gateway dort noch einmal
geprüft wurde. Der Hinweis verschwindet, wenn das Gateway wieder unter seiner
Adresse antwortet. Eine feste Adresse (Reservierung im Router) bleibt
empfehlenswert.

## Störungen

Der lokale Zugang liest auch
die Störungsliste des Gateways und speist sie in dieselbe Störungsverfolgung
wie die Cloud: Dieselbe Störung aus beiden ist eine Störung, ein als Verlauf
markierter Eintrag bleibt Verlauf, eine aktuelle Störung, die das Gateway in
den Verlauf verschiebt, endet (und erscheint erneut, wenn sie wiederkehrt), und
solange die Cloud nicht verfügbar ist, folgen die Störungen der lokalen Liste.
Eine leere lokale Liste oder ein Verlaufseintrag darin beendet allein nie eine
Störung, die die Cloud noch als aktuell meldet. Hat die Cloud nie eine eigene
Störungsliste geliefert, weil sie diese verweigert oder nicht anbietet, oder gibt
es diese nicht mehr, entscheidet die lokale Liste allein. Eine Cloud-Liste, die
bisher nur keine Antwort bekam (zum Beispiel ein Serverfehler), zählt weiter,
während die Cloud sie nach 15 Minuten, einer Stunde und sechs Stunden erneut
liest. Ab der dritten dieser Lesungen ohne Antwort entscheidet die lokale Liste
allein; die Cloud liest die Liste weiter alle sechs Stunden, und sobald sie
antwortet, zählt sie wieder.

## Datenschutz und Sicherheit

- Beide Passwörter liegen im Konfigurationseintrag von Home Assistant, wie die
  Tokens der anderen Verbindungen. Sie sind Teil deiner Home-Assistant-Sicherungen.
  Sie werden nirgendwohin gesendet, auch nicht an das Gateway: Den Schlüssel für
  die Verschlüsselung bildet Home Assistant selbst daraus.
- Der Datenverkehr bleibt im Heimnetz. Es ist einfaches HTTP auf Port 80, dessen
  Inhalt mit dem eigenen Verfahren des Herstellers verschlüsselt ist (AES mit
  einem aus den beiden Passwörtern gebildeten Schlüssel); es ist keine
  TLS-Verbindung, und das Verfahren stammt vom Hersteller, nicht von mir.
- Das Verfahren des Herstellers verschlüsselt dieselbe Nachricht jedes Mal
  gleich und fügt weder Zähler noch Signatur hinzu. Wer den Datenverkehr in
  deinem Heimnetz mitschneiden kann, kann einen mitgeschnittenen Befehl
  deshalb später erneut senden, etwa „Warmwasser an“, ohne die Passwörter zu
  kennen. Das liegt am Verfahren, nicht an der Integration. Wenn dir das
  wichtig ist, setze das Gateway in ein eigenes Netz (VLAN) oder schalte
  **Lokale Werte für vorhandene Entitäten** aus, damit Änderungen
  zuerst über die Cloud gehen.
- Die Diagnose der Integration nennt Zähler, Alter und feste Codes. Sie enthält nie
  ein Passwort, einen Schlüssel, eine Adresse oder eine Gateway-Kennung oder
  Seriennummer.
- Der Zugang schreibt nur Einstellungen der Anlage, wenn eine Änderung den
  lokalen Weg nimmt (siehe [Schreiben](#schreiben)), und nie die eigenen
  Einstellungen des Gateways (Passwörter, Firmware, Netzwerk, Uhr), außer
  einem neuen privaten Passwort an einem zurückgesetzten Gateway über seine
  Reparatur.

## Was Dialog und Status sagen

| Text | Bedeutung |
|---|---|
| Das Gateway hat nicht geantwortet | Keine Verbindung in der Zeit, oder das Gerät unter der Adresse hat die Prüfung anders abgelehnt (etwa HTTP 400 oder 410, vielleicht ein anderes Gerät); Adresse und Port 80 prüfen. |
| Die Antwort ließ sich nicht entschlüsseln | Eines der beiden Passwörter ist falsch oder wurde in der Geräte-App geändert. Meist weicht das private Passwort von dem des Gateways ab; prüfe es in der App, in der du es festgelegt hast, oder lege es wie unter [Voraussetzungen](#voraussetzungen) beschrieben neu fest, am besten in der alten Geräte-App (das Koppeln in der aktuellen App setzt es nicht immer auf dem Gateway). |
| Kein privates Passwort gespeichert | Das Gateway antwortet wie eines, dessen privates Passwort zurückgesetzt wurde. Lege ein neues fest: Die aktuelle App (HomeCom Easy, MyBuderus) fragt beim Koppeln des Gateways danach, oder nutze die alte Geräte-App (Handy im selben WLAN wie das Gateway). Versuche es dann erneut. Auch der Verbindungstest eines bestehenden Zugangs nennt das; ein schon eingerichteter Zugang bietet die Reparatur **Neues privates Passwort am iCom-Gateway setzen** an (siehe [Nach einem Zurücksetzen des Gateways](#nach-einem-zurücksetzen-des-gateways)). |
| Das Gateway ist ausgelastet | Es hat mit einer Überlastungsmeldung geantwortet, sein eigener Kennungspfad lieferte einen Serverfehler, eine Zeitüberschreitung der Anfrage (HTTP 408) oder eine leere Antwort, oder jeder Pfad der Prüfung lieferte einen Serverfehler, eine Zeitüberschreitung der Anfrage oder eine leere Antwort (ein solcher Pfad wiegt schwerer als eine Ablehnung der anderen); später erneut versuchen. |
| Nicht das Gateway der gewählten Anlage | Die eigene Kennung des Gateways ist nicht die der Cloud, und seine Werte widersprechen den Cloud-Werten eindeutig (andere Version, anderer Typ oder andere Marke oder ein weit abweichender Livewert). Bei einer Anlage ohne Cloud-Konto: Das Gateway unter dieser Adresse meldet eine brauchbare eigene Kennung, die nicht die Gateway-ID der Anlage ist. |
| Die Kennung ließ sich nicht speichern | Das Gateway wurde erkannt, seine Kennung ließ sich aber nicht in brauchbarer Form speichern. Es wurde nichts geändert; bitte melde das. |
| Andere Gateway-ID als die eingegebene | Einrichtung ohne Cloud-Konto: Das Gateway unter dieser Adresse meldet eine brauchbare eigene Kennung, die nicht die eingegebene ist. Prüfe Gateway-ID und Adresse. |
| Ein Gerät antwortet, wurde aber nicht als iCom-Gateway erkannt | Ein Gerät unter dieser Adresse lehnt jede Anfrage der Prüfung ab, sodass sich keine Antwort entschlüsseln lässt (zum Beispiel hat ein Router oder eine Kamera diese Adresse bekommen). Prüfe die Adresse. Es wurde nichts gespeichert. |
| iCom-Gateway antwortet unter seiner Adresse nicht wie erwartet (Reparaturhinweis) | Ein laufender Zugang wurde bei drei Prüfungen hintereinander unter seiner Adresse abgelehnt (etwa HTTP 400 oder 410). Prüfe Adresse oder Passwörter über **iCom-Zugangsdaten ändern**; der Hinweis verschwindet, sobald das Gateway wieder erkannt ist. |
| Kein Gateway hat mit diesen Passwörtern geantwortet | Die Suche hat kein Gerät gefunden, dessen Antwort sich mit beiden Passwörtern entschlüsseln lässt. Prüfe sie oder gib die Adresse ein. |
| Mehr als ein Gateway hat geantwortet | Die Suche hat mehrere Gateways gefunden, die mit diesen Passwörtern antworten; gib die Adresse des richtigen ein. |
| Dieser Zugang liest die ganze Anlage in festen Abständen | Zugangsmenü einer Anlage, die ganz über den lokalen Zugang gelesen wird (ohne Cloud-Konto oder mit ausgeschaltetem Cloud-Zugang). Die Zahlen dort und auf der Seite **Lokale Abfragehäufigkeit und Status** sind die der Anlage; es gelten ihre festen Abstände, und die Seite bietet kein Intervall an (#166). |

## Zurück auf 0.9.2

Version 0.9.2 kennt den lokalen iCom-Zugang nicht. Sie hält ihn
für den Zugang eines K40-Gateways ohne Token und lädt den ganzen Eintrag nicht,
auch nicht seinen Cloud-Zugang. Entferne den iCom-Zugang deshalb vorher unter
**Konfigurieren → Verbindungen** (Zugang öffnen, **Zugang entfernen**) oder
spiele nach dem Wechsel die Sicherung von vor dem Update zurück. Ein Eintrag,
der nur den iCom-Zugang hat, lässt sich mit 0.9.2 nicht verwenden.

## Rückmeldung

Das Protokoll ist nach öffentlichen Beschreibungen umgesetzt. Wenn etwas nicht wie beschrieben funktioniert,
schreib mir bitte in einem
[Issue](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues)
oder bei [Share your installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81),
was passiert ist, mit den Diagnosedaten des Eintrags im Anhang (**⋮** neben dem
Eintrag unter „Hubs“ → **Diagnosedaten herunterladen**; der Dateiname beginnt
mit `config_entry-`; die Diagnose eines einzelnen Geräts enthält die Pfade und
den lokalen Zugang nicht). Hilfreich in
einem solchen Bericht: ob die Kennungsprüfung der Einrichtung besteht (und auf welchem Weg, siehe
`identity_method` in der Diagnose), welche Werte
erscheinen und wie lange das Gateway ohne Hänger läuft; ob eine Änderung den
erwarteten Weg nimmt (siehe Diagnose); bei einer Anlage ohne Cloud-Konto auch,
wie lange die erste Erkennung dauert und ob eine lokale Änderung klappt.

## Nicht enthalten

Das Schreiben von Urlaubszeiten, Zeitprogrammen und der Gateway-Uhr über den
lokalen Zugang, eine Wahl, Änderungen nur über einen Weg zu senden,
Aufzeichnungen und die Liste der Firmware-Updates ohne Cloud, die
Cloud-Verbindung des Gateways (XMPP) und Gateways ohne lokale Schnittstelle.

**Ändern des privaten Gateway-Passworts oder Setzen für einen neuen Zugang.**
Nur ein zurückgesetztes Gateway eines schon eingerichteten Zugangs bekommt ein
neues von Home Assistant (siehe
[Nach einem Zurücksetzen des Gateways](#nach-einem-zurücksetzen-des-gateways)).
Sonst lege es wie unter [Voraussetzungen](#voraussetzungen) beschrieben fest: am besten in der alten
Geräte-App (zum Beispiel MyDevice, EasyRemote oder IVT Anywhere) mit dem Handy
im selben WLAN wie das Gateway, oder beim Koppeln in der aktuellen App, die es
aber nicht immer auf dem Gateway setzt. Das Passwort nutzen auch die Cloud-Verbindung des Gateways und andere
Apps; eine fehlgeschlagene Änderung könnte diese Verbindung trennen.
