# Einrichtungsanleitung

Englische Fassung: [Setup guide](setup.md)

Diese Anleitung führt Schritt für Schritt durch Installation und Anmeldung.
Vorwissen zu OAuth, APIs oder der PointT Cloud API ist nicht nötig.

**Bosch/Buderus Home Comfort**, früher **Bosch/Buderus Heating**, verbindet
kompatible Heizungsanlagen von Bosch und Buderus sowie unterstützte weitere
Cloud-Geräte mit Home Assistant. Erkannte Geräte und Entitäten werden
entsprechend ihren gemeldeten Fähigkeiten automatisch angelegt.

Installationen mit 0.8.1 oder älter zeigen noch den früheren Namen
**Bosch/Buderus Heating**. Beide Namen bezeichnen dasselbe Repository und
dieselbe Integration; aktualisiere den vorhandenen Eintrag. Sein gespeicherter
Titel und eigene Geräte- und Entitätsnamen bleiben erhalten. Die folgende
Anleitung verwendet den neuen Projektnamen; nutze den früheren Namen, wo die
installierte Version ihn noch anzeigt.

<!-- site:install -->

## Voraussetzungen

<a id="requirements"></a>

- Home Assistant 2026.5.0 oder neuer (älteren Versionen wird die Integration
  nicht angeboten);
- eine kompatible Heizungsanlage von Bosch oder Buderus mit einem MX300, MX400,
  K30/K30RF, K40/K40RF oder einem anderen kompatiblen PointT-Gateway;
- ein funktionierendes SingleKey-ID-Konto, das bereits mit der Heizungs-App
  verbunden ist;
- ein Benutzerkonto in Home Assistant mit Administratorrechten;
- ein Computer mit einem aktuellen Webbrowser;
- etwa zehn Minuten.

Gib das Passwort deiner SingleKey ID nur auf der offiziellen Webseite von
SingleKey ID ein. Weder Home Assistant noch diese Integration fragen nach diesem
Passwort.

Ein Gateway koppeln, seine Passwörter festlegen und die Nutzungsbedingungen
annehmen bleibt in der App von Bosch oder Buderus: Das sind einmalige Schritte
am Konto, und ein Fehler dabei kann den Zugang sperren. Ist die App verbunden,
übernimmt die Integration.

## Installation

Die Integration steht im Community-Katalog. Ab Home Assistant 2026.11
installiert Home Assistant sie über seinen eingebauten **Marketplace**; HACS
lässt sich dort nicht mehr installieren. Home Assistant 2026.5 bis 2026.10 nutzt
weiter HACS. Beide verwenden denselben Katalog und dieselben Versionen.

<a id="installation-with-the-marketplace"></a>

### Home Assistant 2026.11 oder neuer: Marketplace

1. Öffne **Einstellungen → Marketplace**. Nur Administratoren sehen ihn.
2. Beim ersten Mal liest du den Hinweis und wählst
   **Ich bin mir der Risiken bewusst und stimme zu**, dann **Fortfahren**.
3. Gib **Bosch/Buderus** in das Suchfeld ein und öffne
   **Bosch/Buderus Home Comfort**. Prüfe, dass das Repository
   `SoftwareSchmied/ha-bosch-buderus-heating` ist.
4. Wähle **Installieren**, prüfe die vorgeschlagene aktuelle Version und wähle
   erneut **Installieren**.
5. Die Einrichtung öffnet sich meist direkt; mach mit der Wahl der Verbindung
   unter [Integration hinzufügen](#integration-hinzufügen) weiter. Schließt du
   sie, fügst du die Integration später wie dort beschrieben hinzu. Starte Home
   Assistant nur neu, wenn der Marketplace dazu auffordert.

Ein GitHub-Konto und ein benutzerdefiniertes Repository sind nicht nötig.

In der englischen Oberfläche heißt der Weg
**Settings → Marketplace → Bosch/Buderus Home Comfort → Install**. Den Hinweis
bestätigst du dort mit **I understand the risks and agree** und **Continue**.

#### Wechsel von HACS

Wurde die Integration über HACS installiert, übernimmt Home Assistant sie nach
dem Update auf 2026.11 oder neuer beim Start automatisch in den Marketplace. Die
Integration, ihr Eintrag, ihre Geräte und Entitäten bleiben, wie sie sind, und
künftige Versionen kommen über den Marketplace. Deinstalliere nichts und
installiere nichts neu.

<a id="installation-with-hacs"></a>

### Home Assistant 2026.5 bis 2026.10: HACS

#### HACS ist noch nicht installiert

1. Öffne die offizielle [Installationsanleitung von
   HACS](https://www.hacs.xyz/docs/use/download/download/).
2. Wähle die Installationsart von Home Assistant und folge der Anleitung.
3. Starte Home Assistant neu.
4. Öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen** und suche
   nach **HACS**.
5. Wähle **HACS** und schließe die GitHub-Anmeldung ab, die Home Assistant
   anzeigt.

HACS erscheint danach in der Seitenleiste von Home Assistant.

<a id="install-boschbuderus-heating"></a>
<a id="install-boschbuderus-home-comfort"></a>

#### Bosch/Buderus Home Comfort mit HACS installieren

Die Integration ist im Standardkatalog von HACS enthalten. Du findest sie über
die folgende Suche; HACS benachrichtigt dich über künftige Updates.

1. Öffne **HACS** in Home Assistant.
2. Gib **Bosch/Buderus** oben in das Suchfeld (**Search**) ein.
3. Öffne **Bosch/Buderus Home Comfort**, oder **Bosch/Buderus Heating**, solange
   noch der frühere Name angezeigt wird. Prüfe, dass das Repository
   `SoftwareSchmied/ha-bosch-buderus-heating` ist.
4. Wähle „Herunterladen“ (**Download**).
5. Bestätige die vorgeschlagene aktuelle Version.
6. Starte Home Assistant vollständig neu, wenn HACS dazu auffordert.

> [!NOTE]
> Der Download in HACS installiert die nötigen Dateien.
> **Bosch/Buderus Home Comfort** steht unter
> **Einstellungen → Geräte & Dienste** erst zur Verfügung, nachdem Home
> Assistant neu gestartet wurde.

<a id="repository-does-not-appear-in-hacs-search"></a>

### Nicht in der Suche des Marketplace oder von HACS gefunden

<a id="not-found-in-the-marketplace-or-hacs-search"></a>

Die Integration steht im Community-Katalog. Fehlt sie in deinen Suchergebnissen:

1. Suche im **Marketplace** (oder in **HACS**), nicht im Dialog
   **Integration hinzufügen** von Home Assistant.
2. Entferne Filter, die die Ergebnisse einschränken, etwa die Anzeige nur
   installierter Repositorys, und suche nach **Bosch/Buderus** oder **Buderus**.
3. Prüfe, ob der Katalog erreichbar ist. Meldet der Marketplace oder HACS einen
   Verbindungsfehler oder ein GitHub-Limit, warte die angegebene Zeit ab und
   suche erneut, nachdem der Katalog aktualisiert wurde. Im Marketplace hebt das
   Verbinden mit GitHub (wird mit dem Fehler angeboten) dieses Limit an.
4. Fehlt sie dann immer noch, nenne deine Home-Assistant-Version (bei älterem
   Home Assistant auch deine HACS-Version) und jeden angezeigten Fehler, wenn du
   [Hilfe anforderst](#hilfe-anfordern).

Die Standardinstallation braucht keinen Eintrag als benutzerdefiniertes
Repository. Hast du dasselbe Repository früher von Hand als benutzerdefiniertes
Repository hinzugefügt, nutze diese Installation weiter; eine Neuinstallation
der Integration ist nicht nötig.

<!-- site:add -->

## Integration hinzufügen

1. Öffne **Einstellungen** in Home Assistant.
2. Gehe zu **Geräte & Dienste** und öffne **Integrationen**.
3. Wähle unten rechts **Integration hinzufügen**.

![Integrationsseite von Home Assistant mit der Schaltfläche Integration hinzufügen](images/setup/01-add-integration.jpg)

*Die Schaltfläche befindet sich unten rechts.*

4. Suche nach **Bosch/Buderus** und wähle dann den Namen, den die installierte
   Version anzeigt.
5. Bestätige die Rückfrage von Home Assistant mit **OK**.
6. Wähle, wie Home Assistant die Anlage verbindet:

   - **Cloud-Zugang** verbindet über die Hersteller-Cloud, mit dem App-Konto
     (SingleKey ID) oder mit der Open Web API (nächste Seite). Mit dem
     App-Konto bietet er Bedienung, Zeitprogramme, Urlaube und
     Systeminformationen.
   - **Cloud und lokaler Zugang** (empfohlen, wenn beides möglich ist) richtet
     zuerst den Cloud-Zugang ein und macht dann direkt mit dem lokalen Zugang
     zum Gateway in deinem Heimnetz weiter. Bei einem iCom-Gateway geht es mit
     dem [lokalen iCom-Zugang](icom-local-access.de.md) weiter, bei einem
     K40/K40RF- oder MX400-Gateway mit der lokalen Einrichtung dieses Gateways.
   - **Nur lokaler Zugang** richtet die Anlage über ihr Gateway im Heimnetz ein,
     ohne Konto. Der lokale Zugang eines K40/K40RF-Gateways liest nur: keine
     Bedienung und keine Einstellungen. Er aktualisiert viele Werte häufiger und
     kann technische Werte ergänzen, die die Cloud nicht bietet, etwa zum
     Kältekreis, zu Pumpen und internen Signalen. Die Anlage wird unter ihrer
     Gateway-ID angezeigt, mit dem Hersteller und dem Reglermodell, die das
     Gateway meldet. Ein so eingerichtetes iCom-Gateway wird vollständig vom
     Gateway gelesen und über seinen lokalen Zugang bedient ([ohne
     Cloud-Konto](icom-local-access.de.md#ohne-cloud-konto)).
   - **Unsicher, welcher Zugang? Hier klicken** stellt drei kurze Fragen und
     empfiehlt einen Weg; ein Klick führt in seine Einrichtung
     ([Welcher Zugang passt zu mir?](access-guide.de.md)).

   Die Seiten des Assistenten, der Wahl des Cloud-Wegs und der Open Web API
   bieten **← Zurück**; das Schließen des Dialogs mit X speichert nichts.

   Wird die lokale Einrichtung abgebrochen, bleibt der Eintrag bestehen, und ein
   Reparaturhinweis bittet darum, sie mit **Lokalen Zugang einrichten** in den
   Optionen des Eintrags abzuschließen. Einer nur mit lokalem Zugang
   eingerichteten Anlage lässt sich der Cloud-Zugang später in den Optionen
   desselben Eintrags hinzufügen; die Anlage wird zuerst mit der Cloud
   abgeglichen und dann als dieselbe Anlage weitergeführt (siehe [Cloud später
   hinzufügen](source-selection.de.md#die-cloud-später-hinzufügen)).

Mit **Cloud-Zugang** oder **Cloud und lokaler Zugang** fragt die nächste Seite
**Wie soll sich Home Assistant bei der Hersteller-Cloud anmelden?**

- **Mit meinem App-Konto (empfohlen)** geht unten mit der Marke und der
  Anmeldung mit SingleKey ID weiter.
- **Mit einem eigenen Schlüssel (Open Web API, nur K30/K40 = MX300/MX400)**
  fragt nach dem Gateway und dann nach dem Schlüssel aus dem Entwicklerportal
  des Herstellers: **Ich habe K30/K40 und einen Schlüssel** öffnet das
  Formular, **Ich habe K30/K40, Schritt für Schritt: Schlüssel holen** zeigt,
  wie du einen anlegst, und **Mein Gerät ist ein anderes (iCom, K21) oder ich
  weiß es nicht** empfiehlt stattdessen das App-Konto oder den lokalen Zugang.
  Siehe [Schlüssel für die Open Web API holen](open-web-api.de.md#schlüssel-für-die-open-web-api-holen).
  Bei **Cloud und lokaler Zugang** folgt bei einem K40 die lokale Einrichtung;
  ein K30 hat keinen lokalen Zugang.

Beide Cloud-Wege brauchen eine SingleKey ID und die Anlage in der Heizungs-App.

Für das App-Konto:

![Einrichtungsdialog mit dem früheren Anzeigenamen Bosch/Buderus Heating](images/setup/02-start-integration.jpg)

7. Wähle die Marke der Smartphone-App, die bereits mit der Heizungsanlage
   verbunden ist:

   - **Bosch**, wenn du die Bosch-App nutzt;
   - **Buderus**, wenn du die Buderus-App nutzt.

Die App bestimmt diese Auswahl. Das Logo auf der Wärmepumpe oder der
Inneneinheit allein reicht nicht.

<!-- site:sign-in -->

## Mit SingleKey ID anmelden

<a id="sign-in-with-singlekey-id"></a>

Diese Anmeldung gehört zum App-Konto. Die Open Web API, der zweite Cloud-Weg,
braucht hier keine Anmeldung; du fügst stattdessen einen Schlüssel ein
([Schlüssel für die Open Web API holen](open-web-api.de.md#schlüssel-für-die-open-web-api-holen)).

Home Assistant zeigt jetzt einen Link **SingleKey ID** und darunter ein leeres
Eingabefeld.

**SingleKey ID ist dasselbe Konto, das die App von Bosch oder Buderus verwendet.**
Melde dich mit derselben E-Mail-Adresse oder Mobilnummer und demselben Passwort
an wie in der Heizungs-App. Du brauchst kein neues Konto und kein zusätzliches
Passwort für Home Assistant. Der Einrichtungsdialog erzeugt für jeden
Anmeldeversuch einen neuen Link; öffne den Link deshalb immer direkt aus diesem
Dialog.

![Anmeldeseite von SingleKey ID für Buderus ohne eingegebene Kontodaten](images/setup/03-singlekey-sign-in.jpg)

*Die Seite kann je nach gewählter Marke, Bildschirmgröße und Sprache etwas
anders aussehen. Gib die E-Mail-Adresse oder Mobilnummer des vorhandenen
SingleKey-ID-Kontos ein.*

**Kurzfassung** (der Anmeldedialog zeigt dieselben sechs Schritte mit kleinen
Skizzen):

1. Lass den Dialog geöffnet und öffne seinen Link **SingleKey ID** in einem
   neuen Chrome-Tab auf einem Computer.
2. Drücke in diesem Tab `F12` und öffne **Konsole** (**Console**).
3. Schalte in den Konsoleneinstellungen (Zahnrad) **Protokoll beibehalten**
   (**Preserve log**) ein und leere das Feld **Filter**.
4. Melde dich mit dem SingleKey-ID-Konto deiner Heizungs-App an.
5. Klicke mit der rechten Maustaste auf die blaue App-Adresse in der roten
   Meldung **Failed to launch** oder **Connecting to** und wähle
   **Link-Adresse kopieren** (**Copy link address**).
6. Füge die vollständige Adresse in den Dialog ein und wähle **OK**. Die ganze
   Zeile aus der Konsole geht auch; Home Assistant entnimmt ihr die Adresse.

In Firefox, wenn Chrome sich mit einem gespeicherten Passkey anmeldet und keine
App-Adresse zeigt, oder wenn die Meldung nur das Schema zeigt, etwa
`Failed to launch 'com.bosch.tt.dashtt.pointt:'` ohne Pfad und Code, nutze
stattdessen die [Netzwerk-Methode](#netzwerk-methode-firefox-und-chrome).

Es folgen die ausführlichen Schritte. Verwende dafür Google Chrome auf einem
Computer. Öffne die Entwicklertools vor der Anmeldung und behalte ihre Meldungen
über Seitenwechsel hinweg:

1. Lass den Einrichtungsdialog von Home Assistant geöffnet.
2. Öffne seinen Link **SingleKey ID** in einem neuen Chrome-Tab.
3. Drücke `F12` im Tab von SingleKey ID.
4. Wähle oben in den Entwicklertools **Konsole** (**Console**).

   Öffne die **Konsoleneinstellungen** (**Console settings**) über das kleine
   Zahnrad in der Leiste der Konsole und schalte **Protokoll beibehalten**
   (**Preserve log**) ein. So bleiben Meldungen erhalten, wenn die Anmeldeseite
   weiterleitet. Leere das Feld **Filter** und wähle **Alle Ebenen**
   (**All levels**), damit keine Fehler ausgeblendet werden.

   ![Skizze der Konsoleneinstellungen: das Zahnrad, eingeschaltetes Preserve log und ein leeres Feld Filter](images/setup/04b-console-settings-sketch.png)

   *Eine vereinfachte Skizze: Das Zahnrad öffnet die Einstellungen; schalte
   **Protokoll beibehalten** ein und lass das Feld **Filter** leer.*

   ![Chrome-Entwicklertools mit hervorgehobenem Tab Console](images/setup/04-chrome-console.png)

   *Der hervorgehobene Tab **Console** kann in Chrome einen übersetzten Namen
   haben.*

5. Melde dich mit demselben SingleKey-ID-Konto an, das die Heizungs-App
   verwendet.
6. Schließe alle nötigen Anmeldeschritte ab.
7. Nach der Anmeldung kann die Seite eine Meldung zu Netzwerkproblemen zeigen
   (englisch
   **Are you having network problems? The request could not be completed.**).
   Das bedeutet normalerweise keine gestörte Internetverbindung. Chrome konnte
   lediglich die Weiterleitungsadresse der Smartphone-App nicht öffnen.
8. Suche unten in der Konsole die rote Meldung mit einer blauen App-Adresse. Je
   nach Chrome-Version beginnt sie mit **Failed to launch** oder
   **Connecting to**.
9. Die Meldung enthält eine lange blaue Adresse. Je nach gewählter Marke beginnt
   sie mit einem dieser Werte:

   - Bosch: `com.bosch.tt.dashtt.pointt://app/login?code=...`
   - Buderus: `com.buderus.tt.dashtt://app/login?code=...`

   Manche Chrome-Versionen zeigen nur das Schema, etwa
   `Failed to launch 'com.bosch.tt.dashtt.pointt:'` oder
   `Failed to launch 'com.buderus.tt.dashtt:'`, ohne Pfad und Code. Diese
   Zeile ist nicht verwendbar; melde dich mit der
   [Netzwerk-Methode](#netzwerk-methode-firefox-und-chrome) erneut an.

   ![Chrome-Konsole: Rechtsklick auf die App-Adresse und Copy link address wählen](images/setup/05-copy-link-address.png)

   *Die Markierungen **8** und **9** zeigen die App-Adresse und den richtigen
   Eintrag im Kontextmenü. Der Einmalcode ist im Screenshot verborgen.*

10. Klicke mit der rechten Maustaste auf die blaue Adresse.
11. Wähle **Link-Adresse kopieren** (**Copy link address**). Öffne oder versende
    den Link nicht.
12. Kehre zum Tab von Home Assistant zurück und lass den Einrichtungsdialog
    geöffnet.
13. Füge die vollständige kopierte Adresse mit `Strg+V` in
    **Vollständige Weiterleitungsadresse** ein.
14. Aus Sicherheitsgründen zeigt das Eingabefeld möglicherweise Punkte statt der
    Adresse. Das ist so vorgesehen.
15. Achte darauf, dass die vollständige Adresse kopiert wurde, nicht nur der
    Wert nach `code=`. Stattdessen die ganze Meldungszeile zu kopieren geht
    ebenfalls: Home Assistant entnimmt ihr die App-Adresse, auch mit
    Anführungszeichen oder Zeilenumbrüchen.
16. Wähle **OK**.

Enthält die Konsole keine passende Meldung, nutze die
[Netzwerk-Methode](#netzwerk-methode-firefox-und-chrome) oder folge
[Chrome-Konsole ist leer oder die Weiterleitungsadresse
fehlt](#chrome-konsole-ist-leer-oder-die-weiterleitungsadresse-fehlt). Verwende
immer die Weiterleitungsadresse aus demselben Versuch wie der gerade geöffnete
Einrichtungsdialog von Home Assistant. Eine Adresse aus einem älteren Versuch
wird aus Sicherheitsgründen abgelehnt.

> [!IMPORTANT]
> Die Weiterleitungsadresse enthält einen kurzlebigen Einmalcode. Veröffentliche
> sie nie in einem GitHub-Issue, Chat, Screenshot oder Protokoll.

<!-- site:gateways -->

## Gateways auswählen

Nach erfolgreicher Anmeldung fragt Home Assistant die Gateways ab, die zum Konto
gehören.

1. Wähle jedes Gateway aus, das Home Assistant verwenden soll.
2. Gibt es nur ein Gateway und kein anderes Gerät, ist es bereits ausgewählt.
3. Unterscheide ähnlich benannte Gateways anhand der angezeigten letzten vier
   Zeichen.
4. Wähle **OK**.

Wurde die Geräteliste vor mehr als fünf Minuten geladen, bittet Home Assistant
darum, sie vor dem Speichern neu zu laden. Du bleibst angemeldet; wähle **OK**
und wähle die Geräte erneut aus.

**Bosch/Buderus Home Comfort** erscheint jetzt als eingerichtete Integration.
Öffne **Geräte** auf ihrer Integrationskarte, um die erkannte Heizungstechnik
und die Entitäten zu finden. Die Geräte lassen sich dann Bereichen und
Dashboards zuordnen.

<!-- site:local-k40 -->

## Lokalen Zugang einrichten

<a id="set-up-the-local-access"></a>

Der lokale Zugang liest die Anlage direkt von einem K40- oder K40RF-Gateway im
Heimnetz. Ich habe ihn mit der Gateway-Firmware 15.00.01 geprüft; ältere
Firmware pausiert den lokalen Zugang (siehe
[Kompatibilität](compatibility.de.md#geprüfte-systeme)).

1. Wähle beim Hinzufügen der Integration **Cloud und lokaler Zugang**, oder füge
   den lokalen Zugang später unter
   **Konfigurieren → Verbindungen → Lokalen Zugang einrichten** hinzu.
2. Hat der Eintrag bereits eine Anlage, wähle sie unter **Anlage auswählen**:
   die Heizungsanlage, die du lokal verbindest, also die Wärmepumpe oder den
   Kessel, nicht eine Wallbox oder ein Klimagerät. Die Liste zeigt die
   Gerätenamen; passt nur eine Anlage, ist sie vorausgewählt.
   **Neue Anlage (Gateway nicht im Konto)** ist nur für ein Gateway gedacht, das
   nicht in deinem Konto ist; bei einem Gateway, das dort ist, würde die Anlage
   ein zweites Mal eingerichtet. Ohne Anlage erscheint dieser Schritt nicht.
3. Wähle die gefundene Gateway-Adresse oder gib die IP-Adresse oder den
   Hostnamen des Gateways ein.
4. Bestätige das Zertifikat des Gateways, wenn Home Assistant danach fragt.
5. Melde dich mit den Angaben vom Geräteaufkleber an: Gib **Login** und **Pass**
   vom Aufkleber auf dem Gateway ein. Der Login wird beim Tippen angezeigt; das
   Feld für den Pass lässt sich mit seinem Augensymbol sichtbar machen.
   Leerzeichen und Zeilenumbrüche am Anfang oder Ende, zum Beispiel vom
   Kopieren, werden entfernt. Home Assistant speichert Login und Pass nicht.
6. Gib die lokale Anmeldung am Gateway frei: Drücke die WLAN- und die
   Wireless-Taste gleichzeitig 1 Sekunde lang, warte auf das blaue Signal und
   mach innerhalb von fünf Minuten weiter. Drücke nach einem Tippfehler die
   Tasten erneut, weil das Gateway eine Anmeldung nur innerhalb von fünf Minuten
   nach der Freigabe annimmt. Lehnt das Gateway die Anmeldung weiter ab, obwohl
   die Tasten gedrückt wurden, ist Home Assistant vielleicht nicht im selben
   Netzwerk (Subnetz) wie das Gateway, zum Beispiel in einem anderen VLAN. Hole
   dann den Token auf einem Computer im Netzwerk des Gateways und gib ihn mit
   **Vorhandenen Token verwenden** ein; das Lesen funktioniert aus jedem
   Netzwerk, und der Token läuft nicht ab. Antwortet das Gateway mit einem
   Fehler (HTTP 500), oft direkt nach einem Firmware-Update, mach es etwa
   30 Sekunden stromlos und beginne wieder mit den Tasten.
7. Bestätige das Zertifikat noch einmal. Das Gateway hat ein eigenes Zertifikat
   für den Anmeldeport 9442 und für den Datenport 9443, deshalb kann diese Seite
   zweimal erscheinen.

Meldet die Leseprüfung, dass die Systeminformationen des Gateways noch nicht
vollständig sind, sammelt das Gateway sie noch. Das kann mehrere Minuten dauern;
an einem K40RF mit Firmware 15.00.01 dauerte es bei der ersten lokalen
Einrichtung etwa neun Minuten. Warte einige Minuten und versuche die Leseprüfung
erneut; du musst nicht von vorn beginnen.

Die Einrichtung wartet so lange auf das Gateway wie die regelmäßigen
Lesevorgänge: Eine neue Verbindung hat 6 Sekunden und jede Anfrage 10 Sekunden,
ein langsam antwortendes Gateway an einem schwachen WLAN kommt also trotzdem
durch die Schritte. Antwortet das Gateway gar nicht, zeigt der Dialog den Fehler
nach etwa 6 Sekunden; die Leseprüfung braucht höchstens etwa 40 Sekunden, bis
sie einen meldet.

Zeigt Home Assistant mehr als eine Karte „Entdeckt“ für das Gateway, öffne die
von Bosch/Buderus Home Comfort.

Der lokale Zugang eines K40/K40RF-Gateways liest nur. Beim ersten lokalen Zugang
einer Anlage wird **Lokale Werte für vorhandene Entitäten** eingeschaltet,
sodass vorhandene Entitäten die aktuellen lokalen Werte zeigen; eine vorher
gespeicherte Auswahl bleibt. Bei einer Anlage mit iCom-Zugang ist die Option
eingeschaltet, solange keine Auswahl gespeichert ist. Ohne die Cloud werden
lokale Werte angezeigt, egal was diese Option sagt. Details stehen unter
[Betrieb ohne Cloud](operation-without-cloud.de.md).

### Last auf dem Gateway

Die Dokumentation des Herstellers zum lokalen Zugang nennt keine Last- oder
Ratengrenzen, deshalb taktet sich die Integration selbst. Sie liest in zwei
Spuren, eine für die Reglersignale und eine für alle anderen Werte. Jede Spur
startet den nächsten Lesevorgang erst nach der mittleren Antwortzeit ihrer
letzten Lesevorgänge plus einem Zuschlag, mindestens 100 ms nach dem vorigen
Start. Nach einem Timeout oder einem Serverfehler verdoppelt sich der Abstand
für fünf Minuten (höchstens eine Sekunde), und eine Pause, die das Gateway
verlangt, wird eingehalten (siehe [der lokale Zugang pausiert immer
wieder](#the-local-access-pauses-again-and-again)).

An meiner Anlage (K40RF mit Wärmepumpe) waren das über 88 Stunden etwa 9.400
Anfragen pro Stunde (rund 157 pro Minute), mit drei vom Gateway verlangten
Pausen. Den größten Teil machen die regelmäßigen Werte aus (je nach Art alle
60 Sekunden bis einmal am Tag), dazu die Reglersignale, bis zu zehn schnelle
Werte alle 10 Sekunden und die stündlichen Aufzeichnungen. Die Zahl hängt davon
ab, wie viele Werte eine Anlage anbietet. Einzelheiten stehen unter [lokale
Abfrage](local-polling.md) (englisch).

### Die Adresse des Gateways stabil halten

Viele Router vergeben nach einem Neustart eine andere IP-Adresse. Der lokale
Zugang erreicht sein Gateway dann nicht, bis die Adresse aktualisiert ist. Gib
dem Gateway auf einem von zwei Wegen eine feste Adresse:

- **DHCP-Reservierung:** Reserviere die aktuelle IP-Adresse des Gateways in der
  Geräteliste des Routers. Das funktioniert überall und ist der empfohlene Weg.
- **Hostname:** Gib statt der IP-Adresse den Hostnamen des Gateways ein. Der
  Adressschritt bietet ihn an, wenn Home Assistant das Gateway im Netzwerk
  gefunden hat. Das hilft nur, wenn der Computer, auf dem Home Assistant läuft,
  diesen Namen auflösen kann; nimm im Zweifel die Reservierung.

Solange der lokale Zugang sein Gateway nicht erreicht, wiederholt sein Status
unter **Konfigurieren → Verbindungen** diesen Tipp. Meldet sich das Gateway
unter einer neuen Adresse, prüft die Integration diese Adresse mit einem
TLS-Handshake, ohne den Token zu senden. Nur wenn das Gateway genau das bei der
Einrichtung bestätigte Zertifikat vorlegt, bietet ein Reparaturhinweis an, die
neue Adresse zu verwenden; siehe [eine neue
Gateway-Adresse](local-setup-dialogs.md#a-new-gateway-address). Die Adresse
ändert sich erst, wenn du sie dort bestätigst.

Findet Home Assistant ein Gateway im Netzwerk, zeigt es einen Hinweis zur
Erkennung. Wählst du **Ignorieren**, bleibt dieser Hinweis ignoriert, auch nach
einem Neustart; den lokalen Zugang kannst du trotzdem in den Optionen des
Eintrags hinzufügen. Gibt es noch keinen Eintrag dieser Integration, richtet der
Hinweis das Gateway mit **Nur lokaler Zugang** ein: Fortfahren legt einen
Eintrag ohne Cloud an und öffnet seine lokale Einrichtung, mit der gefundenen
Adresse als Vorschlag. Gibt es einen Eintrag, fragt der Hinweis, zu welcher
vorhandenen Einrichtung das Gateway gehört. Ein Gateway, das ein gespeicherter
lokaler Zugang bereits erreicht (zum Beispiel mit einem Hostnamen gespeichert,
während es eine IP-Adresse meldet), zeigt keinen Hinweis: Ein TLS-Handshake je
gemeldeter Adresse im Heimnetz, ohne Anfrage und ohne Token, zeigt das bei der
Einrichtung bestätigte Zertifikat. Das gesehene Zertifikat wird fünf Minuten
lang behalten und jedes Mal mit den gespeicherten Zugängen verglichen, sodass
ein entfernter Zugang sein Gateway nicht mehr verbirgt. Nachdem ein lokaler
Zugang gespeichert wurde, schließt sich ein offener Hinweis seines Gateways auf
dieselbe Weise, auch wenn der Zugang einen Hostnamen oder eine andere Adresse
verwendet; ein Hinweis, mit dem du bereits fortgefahren bist, bleibt. Kann die
Prüfung dann nicht laufen (ihr Limit an Handshakes ist erreicht oder das Gateway
antwortet nicht), bleibt der Hinweis offen, und du kannst ihn selbst schließen.

<!-- site:operate -->

<a id="everyday-operation-in-the-development-version"></a>

<a id="everyday-operation-from-beta7"></a>

## Tägliche Bedienung

0.8.1 und ältere Versionen enthalten diesen Dialog nicht. Fehlt er, aktualisiere
über den Marketplace oder HACS auf die neueste Version, starte Home Assistant
neu und lade den Browser neu.

1. Öffne
   **Einstellungen > Geräte & Dienste > Bosch/Buderus Home Comfort > Konfigurieren**.
2. Wähle **Anlage bedienen**. Bei mehreren PointT-Gateways wählst du zuerst das
   Gerät.
3. Wähle den Reiter für Heizkreis, Warmwasser oder Anlage. Zusätzliche
   Einstellungen bleiben unter **Weitere Einstellungen** sichtbar.
4. Bearbeite die gewünschten Felder und wähle **Übernehmen**. Warte auf die
   Bestätigung, bevor du eine Änderung als übernommen ansiehst. **Verwerfen**
   oder die Escape-Taste verwirft nicht gespeicherte Änderungen.

In der englischen Oberfläche heißt der Weg
**Settings > Devices & services > Bosch/Buderus Home Comfort > Configure > Operate appliance**.
Der Dialog folgt der Sprache deines Profils. Er ist getrennt von
**Verbindungen**, wo die Gateway-Auswahl und die Abfrage eines Zugangs geändert
werden, und von **Anlage neu durchsuchen**, das die Anlage noch einmal
durchsucht (siehe [Neukonfiguration](reconfiguration.de.md)).

### Bewegen im Dialog Konfigurieren

Jedes Menü unterhalb des Hauptmenüs von **Konfigurieren** endet mit **←
Zurück**, das zum übergeordneten Menü führt: **Verbindungen** zurück zum
Hauptmenü, eine einzelne Verbindung zurück zu **Verbindungen**.
Auswahlformulare bieten **← Zurück** als erste Auswahl an. Eine abgeschlossene
Aktion (eine gespeicherte Einstellung, ein entfernter Zugang, ein geschriebener
Urlaub oder ein geschriebenes Zeitprogramm, eine geplante Suche, ein
Verbindungstest) zeigt ihr Ergebnis auf einer eigenen Seite; **OK** führt
zurück zu dem Menü, aus dem sie kam, sodass sich mehreres in einer Sitzung
erledigen lässt. Auch die erneute Anmeldung bei der Cloud und das Hinzufügen
eines Zugangs laufen im selben Dialog. Die Einstellungen werden sofort
gespeichert; geschlossen wird der Dialog mit **X**. Details stehen unter
[Der Einstellungsdialog](dialogs.de.md#durch-den-dialog-bewegen).

Tippe auf der Geräteseite auf die Klima-Entität des Heizkreises oder auf die
Warmwasser-Entität, um die eigenen Bedienelemente von Home Assistant zu öffnen.
Diese Bedienelemente schreiben sofort. Die ursprünglichen Bedienelemente für
Heizbetriebsart, manuellen Sollwert und Warmwasserbetriebsart bleiben unter
**Konfiguration**, mit ihren IDs und eigenen Namen. Unterstützte Vorgänge und
Grenzen beschreiben die [Heizungsanleitung](heating-controls.md) und die
[Anleitung für PointT-Warmwasser](pointt-hot-water.md).

<!-- site:updating -->

## Aktualisieren

<a id="updating"></a>

Home Assistant zeigt eine verfügbare neue Version unter
**Einstellungen → Updates** (englisch: **Settings → Updates**), ab Home
Assistant 2026.11 über den Marketplace, bei älteren Versionen über HACS. Öffne
sie, lies die Versionshinweise und wähle „Aktualisieren“ (**Update**). Starte
Home Assistant danach neu; nach einem Update über den Marketplace erinnert eine
Reparaturmeldung daran und kann den Neustart für dich auslösen. Lade den Browser
nach einem Update neu, das die Dialoge ändert. Die Integration neu zu
installieren oder vorhandene Entitäten zu löschen ist nicht nötig.

Bevor du zu einer älteren Version zurückgehst: Eine ältere Version kennt die
Open Web API nicht. Stelle deshalb vorher jede Anlage, die sie nutzt, auf das
App-Konto zurück und lege eine Sicherung an
([Zurück zu einer älteren Version](open-web-api.de.md#zurück-zu-einer-älteren-version)).

<a id="beta-versions"></a>

### Testversionen (Vorabversionen)

Betas erscheinen als Vorabversionen und werden nur angeboten, wenn du sie
anforderst:

- **Marketplace:** Öffne
  **Einstellungen → Marketplace → Bosch/Buderus Home Comfort**, wähle im
  Drei-Punkte-Menü **Vorabversionen einschließen** und bestätige mit
  **Einschließen** (englisch: **Include pre-releases**, **Include**). Das Update
  erscheint dann unter **Einstellungen → Updates**. „Vorabversionen
  ausschließen“ (**Exclude pre-releases**) schaltet das wieder aus; eine
  installierte Beta bleibt, bis eine neuere stabile Version erscheint. Eine
  einzelne Version wählst du mit **Andere Version installieren**
  (**Install another version**).
- **HACS (Home Assistant 2026.5 bis 2026.10):** Öffne die Integration in HACS
  und schalte bei der Wahl der Version **Show beta versions** (Beta-Versionen
  anzeigen) ein.

Mach vorher ein vollständiges Backup von Home Assistant. Zu einer früheren
Version zurückzukehren ist nur sicher, indem du dieses Backup wiederherstellst.

<!-- site:remove -->

## Integration entfernen

1. Öffne **Einstellungen → Geräte & Dienste** und wähle
   **Bosch/Buderus Home Comfort**.
2. Öffne das Drei-Punkte-Menü des Eintrags und wähle **Löschen**. Nur einen
   lokalen Zugang entfernst du mit **Zugang entfernen** in den Optionen des
   Eintrags.
3. Nach dem Löschen des letzten Eintrags fragt Home Assistant ab 2026.11, ob die
   Integration auch aus dem Marketplace deinstalliert werden soll:
   **Deinstallieren** entfernt ihre Dateien (später auch im Marketplace über das
   Drei-Punkte-Menü → **Deinstallieren**). Bei älteren Versionen entferne sie
   auch in HACS. Starte Home Assistant danach neu, wenn es dazu auffordert.

Was das Entfernen bewirkt und was nicht:

- Die Entitäten, Geräte und die eigenen gespeicherten Dateien der Integration
  für diesen Eintrag (Bestand bekannter Entitäten, Störungen,
  Anlagenaufzeichnungen, Einrichtungsverlauf) werden gelöscht.
- Die Langzeitstatistiken, die Home Assistant für die Entitäten aufgezeichnet
  hat, bleiben in der Datenbank, bis du sie unter
  **Entwicklerwerkzeuge → Statistiken** löschst.
- Die im Eintrag gespeicherten Anmelde-Tokens werden mit ihm gelöscht. Die
  Integration sendet dafür nichts an die Cloud; sie meldet dich nicht bei
  SingleKey ID ab.
- Tokens auf dem Gateway werden nie automatisch widerrufen (nur der Token einer
  Anmeldung, die nicht abgeschlossen werden kann, siehe [lokale
  Anmeldung](local-enrollment.md)). Um den Token eines lokalen Zugangs zu
  widerrufen, schalte diese Auswahl unter **Zugang entfernen** ein, bevor du ihn
  entfernst (siehe [lokale
  Anmeldung](local-enrollment.md#tokens-on-the-gateway)).

<!-- site:limitations -->

## Bekannte Einschränkungen

- **Bedienen eines K40 braucht die Cloud.** Der lokale Zugang eines K40-Gateways
  liest nur: Er bietet keine Bedienung und keine Einstellungen. Eine Änderung
  wird nur gesendet, solange die Cloud antwortet, und anschließend
  zurückgelesen; schlägt das fehl, meldet Home Assistant die Änderung als
  fehlgeschlagen, und es wird nichts von selbst erneut gesendet. Ein
  iCom-Gateway nimmt Änderungen auf demselben Weg an wie seine Werte und über
  den anderen Weg, wenn der erste sie nicht annehmen kann, auch bei einem
  Cloud-Ausfall (siehe [lokaler
  iCom-Zugang](icom-local-access.de.md#schreiben)).
- **Feste Abfrageintervalle.** Die Cloud wird je Wertegruppe in festen
  Intervallen gelesen (ein Cloud-schonendes Profil verlangsamt sie), damit das
  Anfragelimit der Cloud nicht erreicht wird. Nach wiederholten Fehlern oder
  einem Limit pausiert die Integration von selbst (siehe
  [Anfrageverhalten](request-behavior.md)). Der lokale Zugang hat sein eigenes
  Intervall in den Optionen.
- **Nur, was das Gateway meldet.** Entitäten gibt es für die Ressourcen, die das
  Gateway meldet, mit den Grenzen und Werten, die es meldet. Eine Ressource, die
  fehlt, nicht schreibbar ist oder mit einem Fehler antwortet, ergibt keine
  Entität, und neue Funktionen sind als erwartet, aber nicht getestet
  gekennzeichnet, wo ich sie nicht an einer echten Installation testen konnte.
- **Wärmezähler fallen beim Abtauen kurz.** Die erzeugte Wärme einer Wärmepumpe
  sinkt während einer Abtauung kurz; siehe
  [Energie-Dashboard](entities.md#energy-dashboard).
- **Ein App-Konto je Home Assistant.** Ein zweites App-Konto, etwa für ein
  zweites Haus, kannst du noch nicht einrichten, auch nicht in einem weiteren
  Eintrag: Seine Einrichtung endet noch vor der Frage
  nach der Marke. Weitere Gateways und Geräte des Kontos wählst du unter
  **Konfigurieren → Verbindungen →** App-Konto
  **→ Geräte suchen und auswählen** aus. Ein Eintrag kann das App-Konto und die
  Open Web API nebeneinander haben; jede Anlage nutzt einen Cloud-Zugang, und
  jedes Gateway gehört zu einem Eintrag
  ([Welche Anlagen](open-web-api.de.md#welche-anlagen)).
- **Open Web API: seltener und weniger Einstellungen.** Die Open Web API
  bedient nur K30/K30RF- und K40/K40RF-Gateways. Sie liest seltener als das
  App-Konto, weil alle Programme mit eigenem Schlüssel am selben Gateway seine
  Anfragen des Tages teilen, und sie ändert bis zu 10 Haupteinstellungen;
  Zeitprogramme und Urlaube sind darunter nicht verfügbar
  ([Grenzen der Open Web API](open-web-api.de.md#open-web-api-grenzen-schlüssel-erneuern-fehlerbilder)).
- **Als Cloud-Abfrage angezeigt.** Home Assistant erlaubt je Integration eine
  Verbindungsklasse, und diese Integration ist als *Cloud-Abfrage* (cloud
  polling) eingetragen. Ein K40/MX400- oder iCom-Gateway funktioniert auch nur
  mit einem lokalen Zugang, ohne die Cloud.
- **Voraussetzungen.** Home Assistant 2026.5.0 oder neuer und für den
  Cloud-Zugang ein Gateway, das mit dem Konto deiner Heizungs-App verbunden ist.
  Ein Gateway koppeln, seine Passwörter festlegen und die Nutzungsbedingungen
  annehmen bleibt in der App von Bosch oder Buderus: Das sind einmalige Schritte
  am Konto, und ein Fehler dabei kann den Zugang sperren. Ist die App verbunden,
  übernimmt die Integration.

<!-- site:troubleshooting -->

## Fehlerbehebung

<a id="troubleshooting"></a>

### Die neuen Bedienelemente fehlen oder sehen anders aus

- Prüfe die installierte Version der Integration und ihre Versionshinweise.
  0.8.1 und ältere Versionen enthalten den oben beschriebenen PointT-Dialog
  sowie die Klima- und die Warmwasser-Entität nicht.
- Starte Home Assistant nach der Installation einer Version, die sie enthält,
  neu und lade den Browser neu. Prüfe auch deaktivierte Entitäten.
- Entitäten richten sich nach den Ressourcen, die jeder Kreis anbietet. Fehlt
  eine gültige Fähigkeit, kann eine kombinierte Entität ausbleiben; vorhandene
  einzelne Bedienelemente können trotzdem verfügbar sein. Die
  [Heizungsanleitung](heating-controls.md) erklärt die Verfügbarkeit und die
  Einschränkungen des Automatikbetriebs.
- Ein Wechsel der Profilsprache übersetzt die Dialoge, benennt aber keine
  Entitäten um. Namen folgen der Systemsprache oder einem eigenen Namen; siehe
  die [Sprachanleitung](resource-names-and-languages.md).

### Entitäten sind nach einem Neustart „nicht bereitgestellt“ oder nicht verfügbar

- **Alle Entitäten nach einem Neustart nicht verfügbar:** Antwortet die Cloud
  nicht, während Home Assistant startet, startet jeder Cloud-Zugang seine
  Anlagen mit den Ressourcen, die er bei einem früheren Start gefunden hat
  (höchstens 30 Tage nach ihrer letzten Bestätigung). Die Entitäten existieren,
  sind aber nicht verfügbar, bis die Cloud wieder antwortet; ihre Werte kommen
  dann innerhalb eines Abfragezyklus zurück, ohne Neustart. Das Protokoll zeigt
  eine Warnung, die mit `PointT start-up failed temporarily` beginnt.
- **Alle Entitäten „nicht bereitgestellt“:** Das passiert nur ohne einen solchen
  gespeicherten Bestand, zum Beispiel direkt nach der Installation oder einem
  Upgrade, oder wenn die Anlage mehr als 30 Tage lang nicht erfolgreich
  geantwortet hat. Home Assistant versucht es dann von selbst erneut: Der
  Cloud-Zugang startet die Anlage zuerst nach einer Minute neu und wartet dann
  jedes Mal doppelt so lange, bis zu 30 Minuten (die Einrichtung älterer
  Einträge wiederholt Home Assistant). Verweigert die Cloud die Daten mit HTTP
  428, wird die Wartezeit stattdessen länger, siehe [Die Cloud liefert keine
  Daten für ein
  Gateway](#die-cloud-liefert-keine-daten-für-ein-gateway-http-428).
- **Andere Cloud-Geräte** (Klimageräte, Luftreiniger, Luftentfeuchter oder
  Warmwasserbereiter) halten den Start ebenfalls nicht auf. Können sie sich beim
  Start von Home Assistant nicht anmelden, verbinden sie sich im Hintergrund,
  und ihre Entitäten kommen zurück, sobald die Verbindung steht; bis dahin
  werden sie als „nicht bereitgestellt“ angezeigt. Das Protokoll zeigt
  `Other cloud devices could not sign in during start-up`.
- **Einige Entitäten „nicht bereitgestellt“:** Fehlten nach dem Start Teile der
  Anlage, sucht die Integration sie 5, 15 und 60 Minuten später erneut und
  danach alle sechs Stunden, bis ein Tag vergangen ist. Das Protokoll nennt die
  fehlenden Teile als Pfadvorlagen. Teile, die ein früherer Start gelesen hat,
  werden ab der ersten Stunde stündlich gesucht (solange sie innerhalb der
  letzten 30 Tage gelesen wurden), und erneut in kurzen Abständen, wenn das
  Gateway nach einem Ausfall antwortet, zum Beispiel nach einem Stromausfall der
  Heizungsanlage. Ein Bedienelement, das länger als eine Stunde fehlt, zeigt
  einen Reparaturhinweis mit seinem Namen und der Zeit, seit der es fehlt; der
  Hinweis verschwindet von selbst, sobald das Bedienelement zurück ist. Neuladen
  hilft nicht, solange das Gateway den Teil nicht meldet.
- **Ein Bedienelement „nicht bereitgestellt“, weil das Gateway seine
  Einstellung nicht mehr anbietet:** Antwortet das Gateway beim Start, dass es
  eine Einstellung nicht gibt (zum Beispiel HTTP 404 für die Zeiten des
  Flüstermodus nach einem Firmware-Update), nennt derselbe Reparaturhinweis die
  Auswahl, Zahl oder den Schalter nach einer Stunde, auch wenn sich kein
  früherer Start daran erinnert. Die Entität bleibt in der Registry. Bietet das
  Gateway die Einstellung wieder an, kommt sie mit derselben Entity-ID zurück,
  nach der nächsten Suche, einem Neustart oder über **Konfigurieren → Anlage neu
  durchsuchen**. Bleibt die Einstellung weg und brauchst du das Bedienelement
  nicht mehr, lösche die Entität; der Hinweis nennt sie dann nicht mehr. Keine
  Antwort in der vorgesehenen Zeit zählt nicht als „nicht vorhanden“.
- **Energiepreise einer Hybridanlage:** Manche Anlagen bieten keine
  Energiepreise an, solange die Hybrid-Regelungsstrategie nicht
  *Kostenoptimiert* ist (beobachtet an einem MX300 mit *Wärmepumpe optimiert*).
  In dieser Zeit nennt der Reparaturhinweis die Preis-Zahlen nicht, auch wenn
  der ganze Preisbereich fehlt. Nach dem Wechsel auf *Kostenoptimiert* zählen
  sie erst ab dem Wechsel als fehlend, und Preise, die ein früherer Start in
  den letzten 30 Tagen gelesen hat, werden innerhalb weniger Minuten erneut
  gesucht, ohne dass der Suchplan neu beginnt; Preise, die eine Stunde danach
  noch fehlen, werden genannt.
- **Sollwerte, die die Betriebsart nicht nutzt:** Manche Gateways (beobachtet
  an einem KM200 mit iCom) bieten den manuellen Sollwert eines Heizkreises im
  Automatikbetrieb nicht an, und eine Zone bietet nur den Sollwert ihrer
  aktuellen Betriebsart an. Der Reparaturhinweis nennt einen fehlenden
  Sollwert nur, solange die aktuelle Betriebsart seines Heizkreises oder
  seiner Zonenseite ihn nutzt: den manuellen in `manual`; den temporären in
  `auto`, bei einem Heizkreis nicht, solange sein Status Leerlauf oder Kühlen
  meldet; auf einer Kühlseite nur den Sollwert der Kühl-Betriebsart `manual`,
  bei einem Heizkreis nur mit Raumtemperaturregelung, auch außerhalb der
  Kühlsaison. Eine Seite in `off` oder mit unbekannter oder seit dem Start
  der Integration noch nicht gelesener Betriebsart nennt keinen; schlägt das
  Lesen der Betriebsart später fehl, gilt die zuletzt gelesene weiter. Nach
  dem Wechsel in eine Betriebsart, die einen
  Sollwert nutzt, nennt er ihn erst, wenn er eine Stunde danach noch fehlt.
  Jeder Heizkreis und jede Seite einer Zone folgt der eigenen Betriebsart.

Die Diagnosedaten zeigen beides je Gateway unter `startup_inventory` und
`discovery_recovery`.

### Ein Gerät, das es nicht mehr gibt

Ein Gerät der Integration lässt sich auf seiner Geräteseite löschen
(**⋮ > Löschen**), sobald es keine Entität mehr hat, zum Beispiel ein am
Regler entfernter Heizkreis. Eine deaktivierte Entität und eine nicht mehr
bereitgestellte Entität zählen ebenfalls: Lösche zuerst diese Entitäten (auf der
Entitätsseite oder unter **Einstellungen > Geräte & Dienste > Entitäten**), dann
das Gerät. Solange das Gerät oder ein darüber verbundenes Gerät noch eine
Entität hat, bietet Home Assistant kein Löschen an, damit keine Einstellung
einer Entität verloren geht. Meldet die Anlage das Gerät wieder, legt der
nächste Start es neu an.

### Chrome-Konsole ist leer oder die Weiterleitungsadresse fehlt

Eine leere Konsole zeigt nicht, ob die Anmeldung abgeschlossen wurde oder der
Browser versucht hat, die App-Adresse zu öffnen. Sie reicht nicht aus, um einen
abgelaufenen Token zu erkennen.

1. Starte in Home Assistant einen neuen Anmeldeversuch. Lass diesen Dialog
   geöffnet und öffne seinen Link **SingleKey ID** in einem neuen Chrome-Tab.
   Verwende diesen Link, kein Lesezeichen und nicht die allgemeine Webseite von
   SingleKey ID.
2. Drücke im **Tab von SingleKey ID** vor der Anmeldung `F12` und wähle
   **Konsole** (**Console**). Öffne das kleine Zahnrad **Konsoleneinstellungen**
   (**Console settings**) und schalte **Protokoll beibehalten**
   (**Preserve log**) ein. Leere **Filter** und wähle **Alle Ebenen**
   (**All levels**). Lass die Entwicklertools geöffnet, während du alle
   Anmeldeschritte abschließt.
3. Nach der Anmeldung kann SingleKey ID eine Seite zeigen, die eine
   Weiterleitung ankündigt, etwa in rund drei Sekunden, und dann passiert
   nichts. Wähle den Link oder die Schaltfläche auf dieser Seite; erst danach
   erscheint die App-Adresse in der Konsole. Kopiere nicht die Adresse dieser
   Seite selbst (`singlekey-id.com/...`): Sie ist keine App-Adresse, und der
   Dialog weist darauf hin, wenn sie eingefügt wird.
4. Suche nach **Failed to launch** oder **Connecting to** und der Adresse
   `com.bosch...://` beziehungsweise `com.buderus...://`. Erscheint sie, nutze
   **Link-Adresse kopieren** (**Copy link address**) und füge die vollständige
   Adresse in den noch geöffneten Dialog von Home Assistant ein. Zeigt die
   Meldung nur das Schema, etwa `Failed to launch 'com.bosch.tt.dashtt.pointt:'`
   ohne Pfad und Code, nutze die
   [Netzwerk-Methode](#netzwerk-methode-firefox-und-chrome).
5. Andere Browser, etwa Firefox oder Edge, zeigen diese Meldung manchmal gar
   nicht. Nutze dort die
   [Netzwerk-Methode](#netzwerk-methode-firefox-und-chrome); sie funktioniert in
   Firefox und Chrome gleichermaßen. Meldet sich Chrome mit einem gespeicherten
   Passkey an, zeigt die Konsole eventuell nur ein blockiertes Absenden eines
   Formulars (Content Security Policy), etwa *Sending form data to
   'com.bosch…://app/login…' … blocked*, ohne Code. Nutze dann die
   Netzwerk-Methode oder einen anderen Browser.
6. Erscheint keine Adresse, merke dir die Seite, die nach der Anmeldung
   angezeigt wird. Ist es die Startseite des SingleKey-ID-Kontos, folge [Nach
   der Anmeldung erscheint die Startseite von SingleKey
   ID](#nach-der-anmeldung-erscheint-die-startseite-von-singlekey-id).
   Andernfalls [fordere Hilfe an](#hilfe-anfordern) und nenne deine
   Chrome-Version, dein Betriebssystem, deine Home-Assistant-Version und die
   Version der Integration sowie jeden sichtbaren Fehler auf der Seite. Schreib
   dazu, ob die Entwicklertools schon vor der Anmeldung geöffnet waren.

Jeder Anmeldeversuch in Home Assistant gilt zehn Minuten. Starte danach einen
neuen Versuch und verwende dessen neuen Link. Lösche dafür keinen vorhandenen
Eintrag der Integration. Bittet dich eine Meldung zu einem Anfragelimit zu
warten, warte diese Zeit ab, bevor du es erneut versuchst.

Wenn du die Seite beschreibst, nenne nur ihre Domain und ihren Pfad und lass
alles ab `?` oder `#` weg. Teile nicht die Weiterleitungsadresse der App,
Anmeldecodes, Tokens oder Kontodaten. Prüfe jeden Screenshot vorher auf diese
Angaben.

**Protokoll beibehalten** verhindert, dass Meldungen bei Seitenwechseln gelöscht
werden; es garantiert nicht, dass Chrome die erwartete Weiterleitungsmeldung
erzeugt. Die Einstellung ist in der [Dokumentation von
Chrome](https://developer.chrome.com/docs/devtools/console/reference#persist)
beschrieben.

### Netzwerk-Methode (Firefox und Chrome)

Die App-Adresse ist auch das Ziel einer Weiterleitung, die der Browser in seinem
Tab **Netzwerk** (**Network**) festhält. Das funktioniert in Firefox und Chrome,
auch wenn die Konsole nichts, nur das Schema der Adresse oder nur ein
blockiertes Absenden eines Formulars zeigt (zum Beispiel mit einem in Chrome gespeicherten Passkey).

1. Starte in Home Assistant einen neuen Anmeldeversuch. Lass diesen Dialog
   geöffnet und öffne seinen Link **SingleKey ID** in einem neuen Tab.
2. Drücke in diesem Tab **vor der Anmeldung** `F12` und wähle **Netzwerk**
   (**Network**). Schalte **Protokoll beibehalten** (**Preserve log**) ein
   (Chrome: Kontrollkästchen in der Leiste des Netzwerk-Tabs; Firefox: Zahnrad
   in der Leiste des Netzwerk-Tabs → **Logs beibehalten** (**Persist Logs**)),
   damit die Liste beim Seitenwechsel erhalten bleibt.
3. Melde dich mit dem SingleKey-ID-Konto deiner Heizungs-App an und schließe
   alle Schritte ab.
4. Gib `callback` in das Filterfeld des Netzwerk-Tabs ein und wähle die Anfrage
   `callback` mit dem Status **302**.
5. Suche unter **Header** (**Headers**) → **Antwort-Header**
   (**Response Headers**) den Eintrag `location`. Sein Wert ist die App-Adresse
   (`com.bosch.tt.dashtt.pointt://app/login?code=...` oder
   `com.buderus.tt.dashtt://app/login?code=...`). Kopiere den vollständigen Wert
   (Firefox: Rechtsklick → **Wert kopieren** (**Copy Value**); Chrome: den Wert
   markieren und kopieren). Die ganze Zeile `location: ...` geht auch.
6. Füge ihn in den noch geöffneten Dialog von Home Assistant ein und wähle
   **OK**.

Es gelten dieselben Regeln wie bei der Konsole: nur die Adresse des aktuellen
Versuchs verwenden, innerhalb von zehn Minuten, und sie niemals weitergeben.

### Nach der Anmeldung erscheint die Startseite von SingleKey ID

Eine Adresse wie `https://singlekey-id.com/en-us/home` ist nicht das nötige
Anmeldeergebnis und darf nicht in Home Assistant eingefügt werden.

1. Kehre zum Tab von Home Assistant zurück.
2. Öffne den im Einrichtungsdialog angezeigten Link **SingleKey ID** erneut.
   Öffne SingleKey ID nicht über ein Lesezeichen oder durch Eintippen der
   Webseitenadresse.
3. Erscheint wieder die Startseite, schließe den Einrichtungsdialog.
4. Füge **Bosch/Buderus Home Comfort** erneut hinzu und wiederhole die Anmeldung
   mit dem neu erzeugten Link.

### Der Browser öffnet die Heizungs-App

Kehre zum Browser zurück und wiederhole die Anmeldung auf einem Computer. Fragt
der Browser, bevor er die App öffnet, wähle **Abbrechen**. Drücke vor dem
nächsten Versuch `F12` und öffne die Konsole. Kopiere dann die vollständige
Adresse `com.bosch...://` oder `com.buderus...://` aus der Meldung
**Failed to launch** oder **Connecting to**, wie oben beschrieben.

### Die Anmeldung mit Tablet oder Telefon funktioniert nicht

<a id="signing-in-with-a-tablet-or-phone-does-not-work"></a>

Einen Teil der Anmeldung auf einem Tablet oder Telefon zu erledigen und die
Adresse auf einen Computer zu kopieren ist fehleranfällig: Die Adresse kann
abgeschnitten werden, aus einem älteren Versuch stammen oder erst ankommen,
nachdem der Versuch abgelaufen ist. Erledige stattdessen die ganze Anmeldung an
einem Computer in einem Browser: Öffne Home Assistant und den Link
**SingleKey ID** aus dem Dialog im selben Browser, melde dich an, kopiere die
Adresse `com.bosch...://` oder `com.buderus...://` aus der Konsole und füge sie
sofort ein.

### Home Assistant meldet eine ungültige Weiterleitungsadresse

- Prüfe, dass die vollständige Adresse eingefügt wurde. Kopiere sie aus der
  roten Meldung **Failed to launch** oder **Connecting to** in der
  Chrome-Konsole.
- Die ganze Meldungszeile, zum Beispiel `Failed to launch '…' because …`, kann
  unverändert eingefügt werden; Home Assistant entnimmt ihr die App-Adresse.
- Eine Zeile nur mit dem Schema, etwa
  `Failed to launch 'com.bosch.tt.dashtt.pointt:'`, enthält keine Adresse.
  Nutze die [Netzwerk-Methode](#netzwerk-methode-firefox-und-chrome).
- Ein Code, dessen abschließendes `-1` beim Kopieren verloren ging, wird
  ergänzt; der Rest der Adresse muss vollständig sein.
- Nur der Code ohne die Adresse reicht nicht: Die Adresse trägt auch den Zustand
  des aktuellen Anmeldeversuchs, und Home Assistant prüft ihn. Der Dialog sagt
  das, wenn nur ein Code eingefügt wird.
- Verwende keine Adresse aus einem älteren Anmeldeversuch.
- Zeigt Home Assistant einen neuen Anmeldelink, öffne diesen Link und wiederhole
  die Anmeldung.
- Prüfe, dass die gewählte Marke Bosch oder Buderus zur App passt.

Jeder Anmeldeversuch gilt zehn Minuten. Läuft er ab, zeigt Home Assistant eine
Erklärung und einen neuen Link **SingleKey ID**. Öffne diesen neuen Link und
wiederhole die Anmeldung; eine Adresse aus dem vorherigen Versuch funktioniert
nicht. Bei einer erneuten Anmeldung bleiben der vorhandene Eintrag der
Integration und die Gateway-Auswahl erhalten. Die Integration muss nicht
gelöscht werden.

### SingleKey ID bittet dich zu warten

Begrenzt SingleKey ID die Anmeldeanfragen, zeigt Home Assistant die verbleibende
Wartezeit in Sekunden. Warte diese Zeit ab und wähle **OK**, um einen neuen
Anmeldelink zu bekommen. Wählst du früher **OK**, wird keine weitere
Token-Anfrage gesendet und die Wartezeit nicht verlängert. Ohne verwertbare
Wartezeit vom Server beträgt die Pause fünf Minuten.

### Der Cloud-Zugang ist nicht erreichbar

Prüfe die Internetverbindung von Home Assistant und warte kurz. Zeigt Home
Assistant **Gateway-Suche wiederholen**, wähle erneut **OK**; eine neue
Anmeldung ist nicht nötig. Dasselbe gilt, wenn der Schritt meldet, dass die
Cloud um eine Pause gebeten hat: Warte und wähle dann **OK**.

### Open Web API

Ein abgelehnter Schlüssel, ein Schlüssel, der kein Gateway erreicht, Werte, die
pausieren, ein Bedienelement, das über diesen Zugang gesperrt ist, eine
Entität, die unter der Open Web API nicht verfügbar ist, oder
**nächste Änderung ab** mit einer Uhrzeit: Ursachen und was hilft, stehen unter
[Fehlerbilder](open-web-api.de.md#fehlerbilder). Ein abgelaufener oder
widerrufener Schlüssel zeigt **Open Web API: neuer Schlüssel nötig**
([Schlüssel erneuern](open-web-api.de.md#schlüssel-erneuern)).

<!-- site:ts-sign-in -->

### Die Anmeldung ging verloren oder das Protokoll meldet, dass der Anmeldedienst nicht geantwortet hat

Zwei verschiedene Meldungen werden leicht verwechselt.

- **„the sign-in service did not answer“** (eine Warnung, einmal je Ausfall):
  Der Anmeldedienst von SingleKey ID hat nicht geantwortet, zum Beispiel wegen
  einer Zeitüberschreitung der Anfrage. Das ist kein Fehler des Gateways, und
  die Integration zählt es nicht für die Schutzpause des Gateways. Die
  Erneuerung wird nach kurzer Wartezeit von selbst wiederholt; solange die
  gespeicherte Anmeldung noch funktioniert, ist nichts zu tun.
- **„The sign-in service did not answer the token renewal started at …“** (eine
  Warnung): Die Anfrage zur Erneuerung hat SingleKey ID vielleicht erreicht,
  aber es kam keine Antwort. Die Meldung nennt den Startzeitpunkt, wie lange die
  Integration gewartet hat und wie lange der aktuelle Zugriffstoken noch gilt;
  sie enthält keinen Token. Die Integration versucht es nach etwa 12 Sekunden
  noch einmal mit demselben Token. Klappt das, ist nichts zu tun. Eine
  Erneuerung, die den Anmeldedienst gar nicht erreicht hat (keine Verbindung),
  wird ohne Warnung bis zu zweimal nach etwa 8 Sekunden wiederholt.
- **„SingleKey ID rejected the token refresh (HTTP 400, invalid_grant)“**: Die
  gespeicherte Anmeldung wird nicht mehr akzeptiert. Das repariert sich nicht
  von selbst, und Home Assistant fordert eine neue Anmeldung an (eine
  Benachrichtigung und die Integrationskarte unter
  **Einstellungen → Geräte & Dienste**). Steht in der Warnung zusätzlich, dass
  der Token „bereits vorher ohne brauchbare Antwort vorgelegt“ wurde („had
  already been presented before without a usable answer“), war die Erneuerung
  schon vorher fehlgeschlagen (zum Beispiel durch eine Zeitüberschreitung) und
  wurde dann abgelehnt; die Liste in der Meldung und die Diagnosedaten
  (`failed_before_rejection`) zeigen, wie diese Versuche fehlgeschlagen sind.
  Ging vorher eine Antwort verloren (siehe oben), zeigt
  **Einstellungen → System → Reparaturen** zusätzlich „Neu anmelden: Eine
  Antwort von SingleKey ID ging verloren“: SingleKey ID hat den Token sehr
  wahrscheinlich in der Antwort ersetzt, die nie ankam. Dieser Hinweis
  verschwindet nach der neuen Anmeldung. Eine neue Anmeldung ist in jedem Fall
  der Ausweg; erledige die ganze Anmeldung an einem Computer in einem Browser,
  siehe [Die Anmeldung mit Tablet oder Telefon funktioniert
  nicht](#die-anmeldung-mit-tablet-oder-telefon-funktioniert-nicht). Die
  vorhandenen Geräte und die Auswahl der Gateways bleiben erhalten.

Wenn du eine verlorene Anmeldung meldest, hänge die Diagnosedatei an, bevor du
dich neu anmeldest: Sie enthält keine Zugangsdaten und zeigt diese Versuche.

<!-- site:ts-428 -->

### Die Cloud liefert keine Daten für ein Gateway (HTTP 428)

<a id="the-cloud-returns-no-data-for-a-gateway-http-428"></a>

Typisch für ein iCom-Gateway (zum Beispiel einen KM200): Für das Gateway
erscheinen keine Entitäten, unter **Einstellungen → System → Reparaturen** steht
„Die Cloud gibt die Daten dieses Gateways nicht frei“, und das Protokoll meldet,
dass die Cloud die Daten eines Gateways mit HTTP 428 (Precondition Required)
verweigert.

Die Cloud beantwortet die Anfragen nach den Hauptdaten der Anlage (zum Beispiel
`/system`, `/gateway` und `/heatingCircuits`) mit Status 428, obwohl sie das
Gateway erreicht. Das deutet auf eine Kopplung des Gateways in der Cloud hin,
die unvollständig ist oder nicht mehr passt, zum Beispiel nachdem das
persönliche Passwort des Gateways zurückgesetzt oder geändert wurde, nicht auf
einen Fehler der Integration oder der Heizungsanlage.

1. Öffne die App, in der das Gateway gekoppelt ist, angemeldet mit demselben
   Konto wie die Integration, und prüfe, ob sie aktuelle Werte des Gateways
   zeigt. Der Hinweis nennt diese App: EasyControl (Bosch) oder MyMode (Buderus)
   bei einem Raumregler, HomeCom Easy (Bosch) oder MyBuderus (Buderus) bei allen
   anderen Gateways, beide Namen, wenn die Marke nicht bekannt ist.
2. Bestätige Nutzungsbedingungen, nach denen die App fragt; noch nicht
   bestätigte Bedingungen können ebenfalls eine Ursache sein.
3. Wurde das persönliche Passwort des Gateways zurückgesetzt oder geändert,
   entferne das Gateway in der App und füge es erneut hinzu; die App fragt dabei
   nach dem persönlichen Passwort. Ein Raumregler, der auf Werkseinstellungen
   zurückgesetzt oder dessen Passwort geändert wurde, muss ebenfalls in der App
   neu gekoppelt werden.
4. Lade die Integration neu (**Einstellungen → Geräte & Dienste**, die drei
   Punkte der Integration, **Neu laden**), um sofort erneut anzufragen. Sonst
   fragt sie von selbst wieder an.

Die Integration fragt in diesem Fall nicht jede Minute an: Nach der ersten
Ablehnung wartet sie 5 Minuten, dann 15 und 30 Minuten und danach jeweils eine
Stunde. Der Hinweis verschwindet von selbst, sobald Daten ankommen, und auch ein
Neuladen der Integration beendet die Wartezeit. Hilft das nicht, öffne ein
[Issue](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues) und
hänge die Diagnosedaten an: `cloud_data_access` zeigt die Ablehnungen und, falls
die Cloud einen geschickt hat, einen kurzen Fehlercode, ohne Passwörter oder
Kennungen (siehe [Cloud-Datenzugriff](diagnostics.de.md)).

Bei einem iCom-Gateway, für dessen Kopplung in diesem Konto die Gateway-Liste
der Cloud kein persönliches Passwort meldet (ein leeres Feld oder kein Feld),
steht unter **Reparaturen** stattdessen „Die Cloud gibt die Daten dieses
iCom-Gateways nicht frei“. Die Kopplung eines iCom-Gateways braucht das
Gerätepasswort und das persönliche Passwort; die Kopplung ist deshalb
wahrscheinlich unvollständig, oder das persönliche Passwort wurde danach am
Gateway zurückgesetzt oder geändert: Entferne das Gateway in der App und füge es
erneut hinzu; die App fragt dabei nach dem persönlichen Passwort. Kennst du es
nicht, lässt es sich am Systemregler zurücksetzen; jede andere App und jedes
andere Konto, das das Gateway mit dem alten Passwort nutzt, muss danach neu
gekoppelt werden. Die Integration sendet selbst nie ein Passwort,
Nutzungsbedingungen oder eine Kopplungsanfrage.

Wenn die Cloud alle Hauptpfade eines iCom-Gateways mit 428 ablehnt, liest die
Integration 15 einzelne Werte der Anlage (Außen-, Vorlauf- und
Rücklauftemperatur, Druck, den ersten Heiz- und Warmwasserkreis) einmal in einer
Sammelanfrage, bei jedem neuen Versuch nach der Pause. Werte, die mit Daten
antworten, werden verwendet: Ihre Entitäten erscheinen, und der Hinweis
verschwindet. Solange die Integration mit diesen einzelnen Werten arbeitet,
liest sie die Hauptpfade einmal pro Stunde in einer Anfrage erneut; sobald sie
mit Daten antworten (eine leere Liste sind keine Daten; zum Beispiel nachdem die
Kopplung in der App repariert wurde), erkennt sie die ganze Anlage von selbst,
ohne Neuladen. Lehnt die Cloud diese Erkennung erneut mit 428 ab und bekommen
die einzelnen Werte keine Antwort (eine Zeitüberschreitung, ein Ratenlimit oder
nur leere Werte), bleiben die verwendeten einzelnen Werte erhalten, es erscheint
kein Hinweis, und die Hauptpfade werden eine Stunde später erneut geprüft.
`cloud_data_access` zeigt, was die einzelnen Werte geantwortet haben, und die
stündliche Prüfung (`leaf_probe`).

Die Cloud kann auch mit HTTP 423 (Locked) antworten: Das Passwort des Geräts
wurde geändert. Dann steht unter **Reparaturen** „Das Gerätepasswort dieses
Gateways wurde geändert“, mit der App wie oben benannt. Verbinde das Gerät in
dieser App erneut; die Integration sendet selbst nie ein Gerätepasswort. Die
Pausen, das Ende des Hinweises und die Diagnosedaten sind dieselben wie bei 428;
`cloud_data_access` zeigt den Status der letzten Ablehnung (`428` oder `423`).

<!-- site:troubleshooting-2 -->

### Die Heizungsanlage wird noch geladen oder wurde nicht erkannt

**Einstellungen → System → Reparaturen** kann für ein
Cloud-Gateway „Die Heizungsanlage wird noch geladen“ oder „Die Heizungsanlage
wurde nicht erkannt“ zeigen. Das Gateway meldet, dass es das Laden der Daten der
Heizungsanlage noch nicht abgeschlossen hat (`/gateway/dataProcessing/status`
ist nicht `completed`), oder dass es noch nach einem Bus sucht oder keinen hat
(`/system/bus` `Detecting` oder `No_Bus`); „nicht erkannt“ wird vorrangig
angezeigt. Bis dahin können Werte und Bedienelemente fehlen. Solange ein Hinweis
besteht, liest die Integration beide Werte bei jeder regulären Aktualisierung
(alle ein bis zwei Minuten) und entfernt den Hinweis von selbst; sobald das
Laden abgeschlossen ist, durchsucht sie die Anlage noch einmal nach Teilen, die
gefehlt haben. Bleibt „nicht erkannt“ bestehen, prüfe die Verbindung zwischen
dem Gateway und der Heizungsanlage. Ein leerer Status löst keinen Hinweis aus,
und Raumregler und iCom-Gateways behalten ihre eigene Behandlung.

### Kein Gateway gefunden

- Öffne die offizielle Heizungs-App und prüfe, dass die Anlage online ist.
- Prüfe, dass das richtige SingleKey-ID-Konto verwendet wurde.
- Prüfe die gewählte Marke.
- Vergleiche das Gateway mit den [unterstützten
  Systemen](compatibility.de.md#unterstützte-systeme-im-überblick). Ist es
  aufgeführt, erstelle eine Fehlermeldung wie unten beschrieben.

### Eine neue Anmeldung findet nicht jede Anlage

<a id="a-new-sign-in-does-not-find-every-system"></a>

Eine neue Anmeldung des Cloud-Zugangs muss dasselbe Konto verwenden wie zuvor;
die Integration vergleicht einen Hash des Kontos und lehnt ein anderes ab. Sie
wird angenommen, wenn mindestens eine eingeschaltete Anlage oder ein weiteres
Gerät dieses Zugangs im Konto erscheint. Fehlende bleiben eingerichtet, aber
nicht verfügbar, und der Reparaturhinweis
**Anlagen im Cloud-Konto nicht gefunden** nennt sie mit ihren letzten Zeichen.
Er verschwindet, wenn sie wieder im Konto erscheinen.

Wurden sie aus dem Konto entfernt, öffne **Konfigurieren → Verbindungen →** den
Cloud-Zugang, schalte sie unter **Verwendung für Anlagen und Geräte** aus und
entferne sie mit **Abgewählte Anlagen vergessen**; das funktioniert für Gateways
und weitere Geräte gleichermaßen. Ihre Geräte und Entitäten bleiben in Home
Assistant, bis du sie löschst. Wurde ein Gateway getauscht, lass es
eingeschaltet: Ein eigener Reparaturhinweis bietet an, die Anlage mit ihrem
Verlauf weiterzuführen.

Ein Cloud-Zugang, der keine Anlage und kein Gerät mehr hat, kann sich nur mit
demselben Konto erneut anmelden. Geht das nicht, entferne den Cloud-Zugang und
füge ihn erneut hinzu.

Eine Anmeldung, die keine der eingeschalteten Anlagen und Geräte findet oder zu
einem anderen Konto gehört, wird abgelehnt, und die bisherige Anmeldung bleibt
erhalten. Findet sie keine davon, zeigt der Dialog sofort einen neuen
Anmeldelink, damit du dich mit dem richtigen Konto erneut anmelden kannst.

### Das Zertifikat des lokalen Gateways hat sich geändert

<a id="the-local-gateway-certificate-changed"></a>

Der lokale Zugang hört auf zu lesen, und der Reparaturhinweis
**Zertifikat des lokalen Gateways geändert** erscheint. Kennst du den Grund, zum
Beispiel ein Update oder Zurücksetzen des Gateways, öffne die Optionen des
Eintrags, wähle den lokalen Zugang und dann **Lokalen Zugang ändern**. Bestätige
dort das neue Zertifikat und melde dich erneut mit den Angaben vom
Geräteaufkleber an; das wird empfohlen. **Aktuellen Token behalten** sendet den
gespeicherten Token mit dem neu bestätigten Zertifikat an das Gerät; der Dialog
warnt vorher davor, wähle es also nur, wenn du sicher bist, dass es dein eigenes
Gateway ist.

### Der lokale Zugang pausiert immer wieder

<a id="the-local-access-pauses-again-and-again"></a>

Ein lokaler K40/MX400-Zugang pausiert seine Lesevorgänge, wenn das Gateway
nicht rechtzeitig antwortet oder die Verbindung ablehnt: 60 Sekunden, dann 120,
dann 300 Sekunden für jeden weiteren Fehlschlag in Folge; eine
Anfragebegrenzung (HTTP 429) oder ein Serverfehler kann bis 600 Sekunden
wachsen. Endet eine Pause, prüft ein einzelner Lesevorgang das Gateway. Erst
wenn das Gateway darauf antwortet, gilt der Zugang wieder als verfügbar
(Protokollzeile *The local access is available again after N s*, **Gateway
erreichbar** an). Es zählt ein gelungener Lesevorgang und auch eine andere
HTTP-Antwort wie 404 für einen Pfad, den das Gateway nicht hat; keine Antwort
in der Zeit, ein Serverfehler, 429, 401 und 403 zählen nicht. Danach läuft der
Zugang langsam an: drei weitere Lesevorgänge laufen einzeln nacheinander, über
die Verbindung der Prüfung, solange sie offen ist, und erst dann lesen beide
Lesespuren wie gewohnt. Die Pausen beginnen erst nach zehn gelungenen
Lesevorgängen in Folge, frühestens eine Minute nach der Prüfung, wieder bei
60 Sekunden; eine Verbindung, die zwischen zwei Fehlschlägen nur wenige
Sekunden antwortet, behält also die längere Pause. Eine neue Verbindung hat
6 Sekunden und ein Lesevorgang insgesamt 10 Sekunden; dieselben Zeiten nutzen
die Apps. Werte
bleiben drei Intervalle lang gültig, eine kurze Pause zeigt also keine Lücke.

Häufige Pausen mit dem Grund `connection` (Attribut `local_pause_reason` von
**Gateway erreichbar**) kommen meist vom Netzwerk zwischen Home Assistant und
dem Gateway, sehr oft von einer schwachen WLAN-Verbindung des Gateways: Prüfe
Signalstärke und Wiederholungen im Router oder Access Point. Am meisten helfen
ein Signal besser als etwa -65 dBm, ein Access Point oder Mesh-Knoten näher am
Gateway, ein fester 2,4-GHz-Kanal (1, 6 oder 11, 20 MHz breit) oder ein
Netzwerkkabel, wo die Installation es erlaubt. Die Diagnose zeigt ohne
zusätzliche Anfrage, wo eine Verbindung scheiterte, unter
`connections[].local[]` in `failure_stages` und `recent_failures` (siehe
[Diagnose](diagnostics.de.md)):

| Stufe | Bedeutung |
|---|---|
| `tcp_connect` | Keine TCP-Verbindung: Das Gateway antwortete nicht rechtzeitig, lehnte ab oder war nicht erreichbar. Meist das Netzwerk oder ein ausgelastetes oder neu startendes Gateway. |
| `tls_handshake` | TCP verbunden, aber die verschlüsselte Verbindung kam nicht rechtzeitig zustande. Meist Paketverlust auf einer schwachen Verbindung. |
| `certificate` | Das Gateway zeigte ein anderes Zertifikat. Der Zugang stoppt, siehe [Das Zertifikat des lokalen Gateways hat sich geändert](#the-local-gateway-certificate-changed). |
| `request_timeout` | Die Anfrage wurde gesendet, und keine Antwort kam rechtzeitig. |
| `response` | Die Antwort begann, brach aber ab. |

Das Debug-Protokoll der Integration nennt jeden fehlgeschlagenen Lesevorgang mit
Stufe und Dauer und jede Pause mit Länge und Grund. Ein Neuladen oder eine
Konfigurationsänderung ist nicht nötig: Der Zugang erholt sich von selbst,
sobald das Gateway wieder antwortet.

### Die gespeicherte Konfiguration kann nicht gelesen werden

Startet der Eintrag nicht und meldet, dass seine gespeicherte Konfiguration
nicht gelesen werden kann, wurde nichts geändert. Stelle ein Backup von vor dem
Problem wieder her, oder lösche den Eintrag und füge die Integration erneut
hinzu.

### Die Integration wird in der Suche nicht angezeigt

Stelle zuerst fest, wo die Suche scheitert:

- **Nicht im Marketplace oder in HACS gefunden:** Prüfe den Suchbegriff, aktive
  Filter und den Zugang zum Katalog wie unter [Nicht in der Suche des
  Marketplace oder von HACS
  gefunden](#nicht-in-der-suche-des-marketplace-oder-von-hacs-gefunden)
  beschrieben.
- **Installiert, aber nicht unter Integration hinzufügen:** Starte Home
  Assistant vollständig neu. Prüfe dann unter
  **Einstellungen → System → Protokolle**, ob es einen Ladefehler mit
  `bosch_buderus_heating` gibt.

## Hilfe anfordern

Hänge die Diagnosedaten des Eintrags an, nicht die eines einzelnen Geräts: **⋮**
neben dem Eintrag (unter „Hubs“) → **Diagnosedaten herunterladen**; der
Dateiname beginnt mit `config_entry-` (siehe [Diagnosedaten
herunterladen](diagnostics.de.md#diagnosedaten-herunterladen)).

Entferne immer die folgenden Daten, bevor du Diagnosedaten teilst:

- Weiterleitungsadressen und OAuth-Codes;
- Zugriffs- und Aktualisierungstokens;
- Gateway-IDs, Seriennummern und Netzwerkkennungen;
- E-Mail-Adressen und andere Kontodaten.

Die Regeln für sichere Diagnosedaten stehen unter [Datenschutz und
Testdaten](privacy-and-fixtures.md).

Fehlermeldungen und Funktionswünsche kannst du über den
[GitHub-Issue-Tracker](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues)
einreichen. Nenne die Version von Home Assistant, die Version der Integration,
das Gateway-Modell und die genaue Fehlermeldung, ohne eine der oben genannten
geheimen oder persönlichen Angaben anzuhängen.
