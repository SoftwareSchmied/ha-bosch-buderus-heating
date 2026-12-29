# Der Einstellungsdialog im Detail

Der Dialog **Konfigurieren** eines Eintrags hält seine Seiten kurz. Diese Seite
sammelt die Details, die die Seiten selbst auslassen, und erklärt, wie sich der
Dialog verhält.

## Durch den Dialog bewegen

- Jedes Menü unterhalb des Hauptmenüs endet mit **← Zurück**. Jedes
  Auswahlformular unter dem Hauptmenü (Urlaubszeiten und die Anlage für einen
  neuen Urlaub, Zeitprogramme, Zeitprogramme der Raumregler und die
  Schaltpunkte ihrer Tage, die Installateureinstellungen der Raumregler, die
  Bedienung der Anlage, die Token-Liste eines Gateways) bietet **← Zurück** als erste Auswahl an, sodass nicht der
  ganze Dialog mit X geschlossen werden muss.
- Jedes Einstellungsformular, das aus einem Menü geöffnet wird (zum Beispiel
  **Verbindungen →** ein Zugang **→ Schnell lesen (10 s)**,
  **Benachrichtigungen**, **Anlage neu durchsuchen** oder **Wallbox**),
  endet mit dem Schalter **← Zurück, ohne zu speichern**. Eingeschaltet führt
  die Schaltfläche des Formulars einen Schritt zurück, zu diesem Menü (bei
  mehreren Wallboxen zu ihrer Liste), und nichts wird gespeichert. Eine nicht
  gesetzte Bestätigung, etwa beim Entfernen eines Zugangs, führt ebenfalls
  zurück. Die Seiten einer Einrichtung oder Anmeldung behalten ihren eigenen
  Weg und enden mit X; die Seiten vor der Anmeldung oder dem Schlüssel haben
  **← Zurück** (siehe unten).
- Ein Formular, das aus einer Auswahl geöffnet wird, endet mit demselben
  Schalter: ein Urlaub oder der Urlaubsmodus unter **Urlaubszeiten
  verwalten**; die Woche, ein Schaltpunkt, das Kopieren eines Tages, die Art
  des Zeitprogramms und das Zurücksetzen der Warmwasserwoche eines
  Raumreglers unter **Zeitprogramme Heizung und Warmwasser**; die Woche
  eines Programms, ein Schaltpunkt, das Kopieren eines Tages, ein neues,
  umbenanntes, kopiertes oder gelöschtes Programm und ein Sondertag unter
  **Zeitprogramme Raumregler**; der neue Wert unter
  **Installateureinstellungen Raumregler**;
  und **Anlage bedienen**. Eingeschaltet führt die Schaltfläche zurück zu der
  Auswahl, aus der das Formular kam (von einem Schaltpunkt zu seinem Tag,
  vom Kopieren eines Tages oder einer Programmaktion zur Woche), und nichts
  wird gespeichert oder gesendet. Eine Auswahl mit nur einem Eintrag öffnet
  diesen sofort (eine einzige Anlage zum Bedienen, ein einziger
  Urlaubsmodus); der Weg zurück führt dann zum Hauptmenü. Ein Formular mit
  einem Feld, das leer beginnt und ausgefüllt werden muss (ein neuer Urlaub,
  ein neuer Schaltpunkt, ein neuer Sondertag), hat beim Öffnen keinen
  Schalter, weil Home Assistant ein Formular nur mit ausgefüllten
  Pflichtfeldern absendet; X schließt es. Sobald das Formular ausgefüllt
  zurückkommt, erscheint der Schalter: nach einem Eingabefehler, bei einem
  neuen Schaltpunkt nach der Wahl einer Temperatur statt einer Stufe und bei
  einem neuen Sondertag zurück von seiner Bestätigung.
- Eine Seite, die eine Änderung vor dem Senden zeigt (ein Zeitprogramm, ein
  Schaltpunkt eines Raumreglers, kopierte Tage oder ein Sondertag vorher und
  nachher, die Art des Zeitprogramms, das Löschen der importierten
  Statistiken, eine Installateureinstellung eines Raumreglers), endet mit demselben Schalter. Eingeschaltet führt die
  Schaltfläche zurück zu dem Formular, in dem die Änderung eingegeben wurde,
  weiterhin mit dieser Änderung ausgefüllt, sodass sie sich korrigieren
  lässt; nichts wird gesendet. Das Löschen eines Urlaubs und Schnell lesen
  nahe der Lastgrenze führen schon mit nicht gesetzter Bestätigung zurück zu
  ihrem ausgefüllten Formular.
- Der Dialog von Home Assistant hat keine eigene Zurück-Schaltfläche, und
  Esc gehört zu Home Assistant, nicht zur Integration: Es geht nie einen
  Schritt zurück. Je nach Home-Assistant-Version bewirkt es nichts oder
  schließt im Hauptmenü den Dialog. X schließt immer den ganzen Dialog;
  was vorher gespeichert wurde, bleibt gespeichert.
- Formulare, auf die ein weiteres Formular folgt, zeigen „Weiter“; das Formular,
  das speichert, zeigt die Schaltfläche, die den Schritt beendet.
- Eine abgeschlossene Aktion (eine gespeicherte Einstellung, ein geschriebener
  Urlaub oder ein geschriebenes Zeitprogramm, eine geplante Suche, ein
  Verbindungstest) zeigt ihr Ergebnis auf einer eigenen Seite. **OK** führt
  zurück zu dem Menü, aus dem die Aktion kam, sodass sich mehreres in einer
  Sitzung erledigen lässt.
- Ein Schaltpunkt eines Raumreglers wird vor und nach der Änderung gezeigt, wie
  bei den Heiz- und Warmwasserprogrammen. Vor **OK** auf dieser Seite wird
  nichts gesendet; die Änderung wird einmal gesendet und zurückgelesen.

## Einrichten: die erste Seite und der Assistent

Die erste Seite der Einrichtung bietet **Cloud-Zugang**, **Cloud und lokaler
Zugang (empfohlen)**, **Nur lokaler Zugang** und **Unsicher, welcher Zugang?
Hier klicken** an. Der Assistent zeigt die Zugänge mit ihren Vor- und
Nachteilen, stellt drei freiwillige Fragen (das Gerät, das die Anlage mit dem
Internet verbindet, ob die Anlage in der Heizungs-App ist, ob sie im selben
Heimnetz ist) und gibt eine Empfehlung: den empfohlenen Weg zuerst, die
Alternativen darunter. Ein Klick führt in die Einrichtung dieses Wegs; schon
Beantwortetes wird nicht noch einmal gefragt. Der Assistent sendet keine
Anfrage. **← Zurück** führt von jeder Seite des Assistenten zur ersten Seite.
Siehe [Welcher Zugang passt zu mir?](access-guide.de.md).

## Die Open Web API einrichten

- **Cloud-Zugang** und **Cloud und lokaler Zugang** fragen zuerst **Wie soll
  sich Home Assistant bei der Hersteller-Cloud anmelden?**: **Mit meinem
  App-Konto (empfohlen)**, **Mit einem eigenen Schlüssel (Open Web API, nur
  K30/K40 = MX300/MX400)** oder **← Zurück**. Beide Cloud-Wege brauchen eine
  SingleKey ID und die Anlage in der Heizungs-App.
- Die nächste Seite fragt nach dem Gateway: **Ich habe K30/K40 und einen
  Schlüssel** öffnet das Schlüsselformular, **Ich habe K30/K40, Schritt für
  Schritt: Schlüssel holen** zeigt die Schritte im Entwicklerportal des
  Herstellers, und **Mein Gerät ist ein anderes (iCom, K21) oder ich weiß es
  nicht** endet früh und bietet das App-Konto oder nur den lokalen Zugang an.
- **Schlüssel eingeben** nimmt den Schlüssel und seine Gültigkeit auf (7, 30,
  90, 180 oder 365 Tage (empfohlen), kein Ablauf oder weiß ich nicht). Die
  Prüfung braucht 1–2 der Anfragen des Tages; der Schlüssel wird nie wieder
  angezeigt. Mit nur einem K30 unter **Cloud und lokaler Zugang** sagt die
  Seite, dass ein K30 keinen lokalen Zugang hat; mit einem K40 folgt die lokale
  Einrichtung.
- Erreicht der Schlüssel mehrere Gateways, listet **Gateways auswählen** sie
  auf; ein Gateway eines anderen Eintrags wird nur genannt. **← Zurück ohne
  Speichern** führt zurück, ohne etwas zu behalten.

Jede dieser Seiten hat **← Zurück**; X schließt den Dialog und speichert
nichts. Siehe [Schlüssel für die Open Web API holen](open-web-api.de.md#schlüssel-für-die-open-web-api-holen).

## Open Web API: neuer Schlüssel nötig

Nimmt das Entwicklerportal den gespeicherten Schlüssel nicht mehr an, zeigt
Home Assistant den Eintrag unter den Integrationen, die Aufmerksamkeit
erfordern. Sein Dialog **Open Web API: neuer Schlüssel nötig** bietet **Neuen
Schlüssel eingeben** und **Schritt für Schritt: Schlüssel holen** an. Die
gewählten Anlagen, ihre Entitäten und ihr Verlauf bleiben
([Schlüssel erneuern](open-web-api.de.md#schlüssel-erneuern)).

## Die Open Web API unter Verbindungen

**Konfigurieren → Verbindungen →** die Open Web API öffnet das Menü dieses
Zugangs: Verbindung testen, ein- oder ausschalten, seine Anlagen, Gateways
suchen, Abfragetakt, Schlüssel ersetzen oder seine Gültigkeit korrigieren,
*Cloud-Zugang einer Anlage ändern*, ein Gateway vergessen, den Zugang
entfernen und **← Zurück**. Seine Statuszeile nennt den Zustand, die freien
Anfragen des Tages und das Ende der Gültigkeit des Schlüssels.
**Verbindungen** bietet an, einen Cloud-Zugang jeder Art hinzuzufügen, die der
Eintrag noch nicht hat. Der Wechsel des Cloud-Zugangs einer Anlage zeigt vor
*Jetzt wechseln* die Seite *Was sich ändert* (siehe
[Neukonfiguration](reconfiguration.de.md#cloud-zugang-einer-anlage-ändern)).

## Sprache der Texte

Feste Texte, einschließlich der Ergebnisseiten, der Ergebnisse des
Verbindungstests, der Einträge **← Zurück** und der festen Auswahlen wie einer
neuen Anlage ohne Cloud, folgen der Sprache deines Benutzerprofils.

Einige Teile werden aus aktuellen Daten gebaut und folgen deshalb der Sprache
des Home-Assistant-Servers: die Liste der Zugänge mit ihrem Zustand, die
Statuszeile eines Zugangs, die Wochenübersicht und die Namen der Schaltpunkte
eines Zeitprogramms sowie allgemeine Anlagennamen wie „Heizungsanlage 1“. Home
Assistant gibt einem Dialog keinen Zugriff auf die Profilsprache, und seine
Übersetzungen können keinen Wert enthalten, der sich mit dem Zustand ändert.

## Namen in Auswahllisten

Anlagen werden mit dem Namen ihres Geräts in Home Assistant aufgeführt (mit
deinem eigenen Namen, wenn du einen vergeben hast). Eine Anlage ohne Gerät in
diesem Eintrag, zum Beispiel eine noch nicht eingerichtete, behält ihre Kennung,
und zwei Anlagen mit demselben Namen bekommen ihre Kennung angehängt. Ein
Programm eines Raumreglers wird mit seinem Namen aufgeführt; seine Nummer
erscheint nur, wenn es keinen Namen hat oder ein anderes Programm denselben
Namen trägt. Geräte des zweiten Cloud-Dienstes (zum Beispiel ein
Wasserenthärter) werden weiterhin mit ihrer Kennung aufgeführt.

Antwortet der zweite Cloud-Dienst nicht (ein Ausfall, keine rechtzeitige Antwort
oder eine angeforderte Pause), listen die Gerätesuche und
**Cloud-Zugang verbinden** trotzdem die Heizungsanlagen auf, wie bei der ersten
Einrichtung: Der Dialog sagt, dass die anderen Geräte nicht abgefragt werden
konnten, bietet keine Änderung an ihnen an und behält die jetzt ausgewählten
Geräte dieses Dienstes. Seine Pause pausiert nie die Cloud der Heizung. Nur wenn
es keine Heizungsanlage aufzulisten gibt, endet der Dialog mit dem Grund (eine
angeforderte Pause wird als solche genannt).

## Erneut anmelden

**Konfigurieren → Verbindungen →** App-Konto **→ Erneut anmelden** öffnet
dieselbe Anmeldeseite von SingleKey ID wie ein neues App-Konto, im selben
Dialog. Nach der Anmeldung wird das Konto so geprüft wie bei einer erneuten
Anmeldung über die Integrationen, die Aufmerksamkeit erfordern (englisch
„Attention required“): Ein anderes Konto wird abgelehnt, und die bisherige
Anmeldung bleibt erhalten. Eine erneute Anmeldung für diesen Zugang, die dort
noch wartet, wird geschlossen, sobald die Anmeldung im Dialog funktioniert hat.
Stellt eine Gerätesuche fest, dass die Anmeldung abgelaufen ist, geht es mit
derselben Anmeldeseite weiter.

Fügst du statt der App-Adresse die Adresse einer Seite von SingleKey ID
(`singlekey-id.com/...`) ein, sagt der Dialog das, und der Anmeldelink bleibt
gültig. Wo du die App-Adresse findest, steht in der
[Einrichtungsanleitung](setup.de.md).

## Lokalen Zugang hinzufügen

**Konfigurieren → Verbindungen → Lokalen Zugang einrichten** fügt einen lokalen
Zugang hinzu: zu einer Anlage, die noch keinen hat, oder als neue Anlage ohne
Cloud. Das Hauptmenü bietet ihn nur an, solange ein Eintrag keinen Zugang hat,
den es auflisten könnte. Ein Gateway, das Home Assistant im Netzwerk findet,
während bereits Einträge bestehen, kann einem davon hinzugefügt oder als neuer
Eintrag mit nur lokalem Zugang eingerichtet werden. Seine Adresse ist in der
lokalen Einrichtung des neuen Eintrags vorausgewählt, auch wenn sich andere
Gateways melden; jede andere Adresse lässt sich weiterhin wählen.

Die lokale Einrichtung bittet je Port einmal darum, ein Zertifikat zu
bestätigen. Die zweite Seite, für den Datenport nach der Anmeldung, hat einen
eigenen Titel. Bleibt der Schalter aus, erscheint ein Hinweis statt noch einmal
derselben Seite; es wird nichts gesendet. Die letzte Seite speichert mit **OK**;
um nichts zu behalten, schließe den Dialog.

## Lokale Werte für vorhandene Entitäten

Solange die Cloud läuft, entscheidet diese Option, ob vorhandene Sensoren den
lokalen Wert eines Messwerts verwenden, den beide Zugänge unter derselben
dokumentierten Ressource liefern. Ohne Cloud (ausgeschaltet, Anmeldung
erforderlich, pausiert, begrenzt oder nicht erreichbar) werden immer lokale
Werte verwendet. Die Option ist standardmäßig eingeschaltet bei neuen
Einrichtungen mit Cloud- und lokalem Zugang sowie bei einer Anlage mit
iCom-Zugang, solange keine Auswahl gespeichert ist; bei einem iCom-Zugang gehen
Änderungen dann zuerst über den lokalen Zugang, außer Urlaubszeiten,
Zeitprogrammen, der Uhr des Gateways und dem Urlaub eines Heizkreises an einem
CAN-Bus, die bei der Cloud bleiben.

Ist die Option eingeschaltet, wird der lokale Wert verwendet, solange er aktuell
ist. Ist der lokale Wert veraltet oder fehlt er, wird der aktuelle Cloud-Wert
verwendet; sind beide veraltet, wird der Sensor nicht verfügbar. Energie-,
Start- und Betriebszeitzähler verwenden ebenfalls den lokalen Wert, wechseln
ihre Quelle aber nur, wenn jeder angezeigte Zählerstand mindestens so hoch ist
wie der zuletzt angezeigte, sodass ein Quellenwechsel sie nie rückwärts zählen
lässt. Einstellbare Werte zeigen weiterhin den Cloud-Wert, solange die Cloud
antwortet; bei einem iCom-Zugang gehen Änderungen zuerst über den lokalen
Zugang, wie oben beschrieben ([Schreiben](icom-local-access.de.md#schreiben)).
Siehe [Quellenauswahl](source-selection.de.md).

## Lokale Abfrage

Die Zahlen auf der Seite zeigen den Stand beim Öffnen des Dialogs. Das Intervall
ist das Ziel für Live-Werte. Einstellungen, Energiewerte und Diagnosewerte
werden alle 5 Minuten gelesen und Zähler alle 15 Minuten, oder in diesem
Intervall, wenn es länger ist; statische Angaben werden täglich gelesen. Ein
Wert wird nach drei verpassten Intervallen nicht verfügbar. Große
Ressourcenmengen können länger dauern. Die Cloud-Abfrage bleibt davon
unabhängig. Werte, die auch die Cloud liefert, werden lokal mindestens so oft
gelesen wie in der Cloud. Siehe [lokale Abfrage](local-polling.md).

Liest der lokale Zugang die ganze Anlage (eine iCom-Anlage ohne Cloud-Konto oder
mit ausgeschaltetem Cloud-Zugang), zählen die Seite und das Menü des Zugangs die
Werte der Anlage, und das Menü des Zugangs zeigt die Uhrzeit seines letzten
Lesens (#166). Die Seite hat dann kein Intervall: Die Anlage wird in
festen Intervallen gelesen (siehe [ohne
Cloud-Konto](icom-local-access.de.md#ohne-cloud-konto)). Das gespeicherte
Intervall bleibt erhalten und gilt, sobald ein Cloud-Zugang die Anlage liest.

## Schnell lesen (10 s)

Ein lokaler K40/MX400-Zugang kann bis zu zehn gewählte Werte alle 10 Sekunden
statt im normalen Intervall lesen. Die Seite schlägt Werte der Wärmepumpe, der
Hybridanlage oder des Kessels unter den aktivierten Entitäten vor (einen Wert,
dessen Entität standardmäßig deaktiviert ist, etwa die Kompressordrehzahl, erst
nach dem Aktivieren), bietet nur aktivierte Entitäten an, die den lokalen Wert
eines Livewerts zeigen (keine Signale des Reglers), je Wert eine und die lokale
zuerst, und nennt gewählte Werte, die nicht schnell gelesen werden können, mit
dem Grund. Ein gespeicherter Wert bleibt gewählt, bis du ihn entfernst, auch
solange das Gateway ihn seit dem Start noch nicht geliefert hat oder gerade
nicht liefert; die Seite nennt ihn als gerade nicht gelesen. Sie nennt außerdem
Werte, die seit dem Start noch nicht gelesen wurden, und wie viele Werte
**Lokale Werte für vorhandene Entitäten** zusätzlich anbieten würde. Sie zeigt
die Auslastung der Datenpunkt-Spur mit den gewählten Werten: Ab 80 % ist eine
Bestätigung nötig, über 100 % wird die Auswahl abgelehnt; solange der Zugang
nicht läuft, lässt sich die Auslastung nicht berechnen, und die Auswahl wird
ohne diese Prüfung gespeichert. Eine geänderte Auswahl braucht keinen Neustart.
Solange das Gateway langsam antwortet oder pausiert oder die Datenpunkt-Spur
voll ausgelastet ist, werden die Werte im normalen Intervall gelesen; der
Menüeintrag zeigt, was gerade gilt, oder dass bei eingeschalteter Auswahl
gerade kein Wert schnell gelesen wird. Schnellere Werte
erzeugen mehr Zeilen in der Datenbank von Home Assistant. Siehe
[lokale Abfrage](local-polling.md#fast-reads-10-s).

## Abfrageprofil der Cloud

**Standard** liest aktuelle Betriebswerte der Heizung jede Minute, Einstellungen
und Energiewerte alle 5 Minuten und langsamere Informationen alle 15 Minuten.
**Cloud-schonend** verdoppelt diese Intervalle. Aktive Störungen werden mit
**Standard** jede Minute und mit **Cloud-schonend** alle zwei Minuten geprüft;
eine Wartungs- oder Infomeldung allein behält die 5 Minuten. Das Profil gilt für
die Abfrage von Heizung und Wallbox des ausgewählten Cloud-Zugangs; weitere
Cloud-Geräte melden Änderungen als Nachrichten. Anmeldung, Geräteprüfungen und
die Bestätigung nach einer Änderung können außerhalb dieses Plans weitere
Anfragen auslösen. Dauert ein Abfragezyklus länger als sein Intervall, startet
der nächste später. Diese Intervalle gehören zum App-Konto; die Open Web API
liest seltener ([Wie oft die Werte aktualisiert
werden](open-web-api.de.md#wie-oft-die-werte-aktualisiert-werden)).

## Anlagenkomponenten

**Konfigurieren → Anlagenkomponenten** listet die Komponenten, die die Anlagen
des Eintrags melden, mit ihrem Gerätenamen auf: mit dem Produktnamen, wo die
Anlage einen meldet, sonst mit dem Namen des Platzes und dem Komponentennamen.
Das Menü bietet den Schritt an, sobald eine Anlage ihre Komponentenliste
gemeldet hat, oder solange die Einstellung eingeschaltet ist. Die Liste folgt
der Sprache des Home-Assistant-Servers. **Komponenten als Geräte anzeigen**
(standardmäßig aus) fügt je Komponente ein Gerät unter dem Gerät des Gateways
hinzu; es enthält keine Entitäten, und der Eintrag wird nicht neu geladen.
Ausschalten entfernt diese Geräte wieder; die Ergebnisseite nennt, wie viele.
Siehe [Anlagenkomponenten](system-components.md#komponenten-geräte-optional) und
[Darstellung der Geräte](device-presentation.md).

## Wallbox

Mit einer Wallbox hat das Einstellungsmenü den Schritt **Wallbox**. Er erlaubt
der Integration, sich vor einem Start zu authentifizieren (standardmäßig aus),
und nimmt den optionalen Authentifizierungsnamen aus der App des Anbieters auf.
Ohne diese Erlaubnis bleibt die Start-Schaltfläche an einer Wallbox, die eine
Authentifizierung verlangt, nicht verfügbar. **Ladeverlauf lesen**
(standardmäßig aus) liest etwa alle 30 Minuten (bei Cloud-schonender Abfrage
alle 60 Minuten) die letzte Ladung und die Netz- und Solarenergie des
laufenden Monats. Das Formular gilt jeweils nur für
eine Wallbox; bei mehr als einer Wallbox fragt der Schritt zuerst, welche. Eine
später hinzugefügte Wallbox startet mit den Standardwerten. Siehe
[Wallboxen](pointt-wallboxes.md).

## Neu konfigurieren (ältere Einträge)

„Neu konfigurieren“ lädt die Integration neu und führt eine vollständige
Erkennung der Ressourcen durch. Verwende es nach einem Firmware-Update oder wenn
sich Heizkreise, Warmwassersysteme, Wärmequellen oder Gateways geändert haben.
**Standard** liest aktuelle Betriebswerte jede Minute; **Cloud-schonend** liest
sie alle zwei Minuten und alle anderen veränderlichen Werte seltener. Ein
Wechsel der App-Marke erfordert eine neue Anmeldung mit SingleKey ID. Ein
Eintrag im aktuellen Format ändert diese Einstellungen unter **Verbindungen**
und sucht mit **Anlage neu durchsuchen** erneut. Siehe
[Neukonfiguration](reconfiguration.de.md).
