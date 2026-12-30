# Open Web API

<!-- site:key -->

## Schlüssel für die Open Web API holen

Die Open Web API ist ein zweiter Weg, K30/K30RF- und K40/K40RF-Gateways über
die Hersteller-Cloud zu erreichen, mit einem eigenen Schlüssel. Den Schlüssel
legst du im Entwicklerportal des Herstellers an und fügst ihn in Home Assistant
ein. Unsicher, welcher Zugang zu deiner Anlage passt? Die Seite
[Welcher Zugang passt zu mir?](access-guide.de.md) stellt drei kurze Fragen.

### Bevor du anfängst

- Ein Gateway K30/K30RF (MX300) oder K40/K40RF (MX400). Die Open Web API
  bedient kein anderes Gateway (iCom, K21) und kein anderes Gerät (Raumregler,
  Klimageräte, Wallboxen); das App-Konto funktioniert mit allen.
- Die Anlage ist mit deiner eigenen SingleKey ID in der Heizungs-App
  registriert und online. Beide Cloud-Zugänge brauchen das.

### Schlüssel anlegen

Das Portal ist englisch beschriftet; diese Anleitung zitiert die Beschriftungen
so, wie das Portal sie zeigt.

1. Öffne das [Entwicklerportal](https://developer.bosch-homecomfortgroup.com/) des
   Herstellers.
2. Melde dich mit derselben SingleKey ID an wie in der Heizungs-App. Das Konto
   des Portals ist sofort nutzbar.
3. Nimm die Nutzungsbedingungen an, falls das Portal danach fragt: nur privat,
   nur eigene oder freigegebene Anlagen, keine Einrichtung für Kunden.
4. Öffne im Menü „Console“ den Punkt „API Keys“. Ein Konto kann bis zu 10
   aktive Schlüssel haben.
5. Trage im Abschnitt „Create API key“ einen Namen in „Key name“ ein.
   Vorausgewählt ist „Read & write“:
   - Wähle „Read only“, wenn Home Assistant nur anzeigen soll (empfohlen).
   - Behalte „Read & write“ nur, wenn Home Assistant die Heizung bedienen soll
     (Betriebsart, Raumsollwert, Warmwasser, Abwesenheit).
6. Wähle die Gültigkeit: „7 days“, „30 days“, „90 days“ (vorausgewählt),
   „180 days“, „365 days“ oder „No expiry“. Empfohlen ist „365 days“; die
   Gültigkeit lässt sich später nicht ändern. Drücke dann „Create“.
7. Die grüne Meldung „Copy your API key now. You will not see it again.“
   heißt: Kopiere den Schlüssel jetzt, er ist nur einmal sichtbar.
8. Füge den Schlüssel in Home Assistant ein und gib die gewählte Gültigkeit an
   (nächster Abschnitt).

### Schlüssel in Home Assistant eingeben

1. Wähle unter **Einstellungen → Geräte & Dienste → Integration hinzufügen**
   die Integration **Bosch/Buderus Home Comfort**, dann **Cloud-Zugang** oder
   **Cloud und lokaler Zugang**.
2. Wähle **Mit einem eigenen Schlüssel (Open Web API, nur K30/K40 =
   MX300/MX400)**. Die nächste Seite fragt nach dem Gateway: **Ich habe K30/K40
   und einen Schlüssel** öffnet das Formular, **Ich habe K30/K40, Schritt für
   Schritt: Schlüssel holen** zeigt die Schritte oben, und bei einem anderen
   Gerät empfiehlt der Dialog das App-Konto oder den lokalen Zugang, bevor du
   ins Portal gehst.
3. Füge den Schlüssel ein und wähle seine Gültigkeit. Home Assistant prüft den
   Schlüssel; die Prüfung braucht 1–2 der Anfragen des Tages. Danach zeigt es
   den Schlüssel nie wieder an.
4. Erreicht der Schlüssel mehrere Gateways, wähle die, die Home Assistant
   verwenden soll. Ein Gateway, das schon zu einem anderen Eintrag gehört, wird
   nur genannt.
5. Bei **Cloud und lokaler Zugang** und einem K40 folgt die Einrichtung des
   lokalen Zugangs ([lokaler Zugang des K40](setup.de.md#lokalen-zugang-einrichten)).
   Ein K30 hat keinen lokalen Zugang.

Die Seite [Integration hinzufügen](setup.de.md#integration-hinzufügen) zeigt
die übrigen Wege. Jede Seite des Dialogs hat **← Zurück**; das Schließen mit X
speichert nichts.

### Gültigkeit und Erinnerung

Home Assistant erinnert dich, bevor der Schlüssel abläuft: 30 Tage vor dem Ende
der angegebenen Gültigkeit, 14 Tage vorher bei einer Gültigkeit bis 90 Tage und
3 Tage vorher bei einem 7-Tage-Schlüssel. Mit **Weiß ich nicht** nimmt es 90
Tage ab dem Tag der Eingabe an. Ein Schlüssel mit **Kein Ablauf** bekommt keine
Erinnerung.

### Schlüssel erneuern

Ein Schlüssel endet mit seiner Gültigkeit, und du kannst ihn jederzeit
widerrufen. Nimmt das Portal den gespeicherten Schlüssel nicht mehr an, fragt
Home Assistant nach einem neuen: Der Eintrag zeigt **Open Web API: neuer
Schlüssel nötig**. Lege wie oben beschrieben einen neuen Schlüssel an und gib
ihn dort ein (**Neuen Schlüssel eingeben** oder **Schritt für Schritt:
Schlüssel holen**). Die gewählten Anlagen, ihre Entitäten und ihr Verlauf
bleiben.

Vor dem Ablauf kannst du den Schlüssel in den Einstellungen des Zugangs
ersetzen: **Konfigurieren → Verbindungen →** die Open Web API **→ Schlüssel**.
Dasselbe Formular korrigiert auch die angegebene Gültigkeit.

### Schlüssel widerrufen

Drücke im Portal unter „API Keys“ das rote Papierkorb-Symbol am Ende der Zeile
des Schlüssels und bestätige im Dialog „Revoke API key?“ mit „Revoke“
(vorausgewählt ist „Cancel“). Die Liste zeigt „Name“, „Access“, „Created“,
„Expires“ (ein Schlüssel ohne Ablauf zeigt „Never“) und „Status“; dort siehst
du die Rechte und das Ende der Gültigkeit jedes Schlüssels.

Widerrufe einen Schlüssel, den du nicht mehr brauchst: nachdem du ihn ersetzt
hast, nachdem du die Anlage auf das App-Konto umgestellt hast oder nachdem du
den Zugang aus Home Assistant entfernt hast. Home Assistant erinnert dich beim
Ersetzen und Entfernen eines Schlüssels daran.

<!-- site:help -->

## Open Web API: Grenzen, Schlüssel erneuern, Fehlerbilder

Die Open Web API ist ein zweiter Weg, K30/K30RF- und K40/K40RF-Gateways über
die Hersteller-Cloud zu erreichen, mit einem eigenen Schlüssel aus dem
Entwicklerportal. Sie kann einspringen, wenn der lokale Zugang ausfällt, und
die wichtigsten Einstellungen der Heizung ändern. Jede Anlage nutzt einen
Cloud-Zugang zur Zeit; du kannst jederzeit zwischen dem App-Konto und der Open
Web API wechseln, ohne Entitäten, Verlauf oder Automationen zu verlieren. Alle
Programme mit einem eigenen Schlüssel für die Open Web API am selben Gateway
teilen sich seine Anfragen des Tages; deshalb liest die Integration seltener
als mit dem App-Konto.

So bekommst du einen Schlüssel:
[Schlüssel für die Open Web API holen](#schlüssel-für-die-open-web-api-holen).

### Welche Anlagen

| Gateway | Open Web API |
| --- | --- |
| K40/K40RF (MX400) | ja: allein oder mit dem lokalen Zugang (die Werte kommen vom lokalen Zugang, die Einstellungen über die Open Web API) |
| K30/K30RF (MX300) | ja: allein (ein K30 hat keinen lokalen Zugang) |
| K21/K21RF (MX210, MX220) | nein: App-Konto |
| iCom (KM200, IP-Modul) | nein, die Open Web API lehnt dieses Gateway ab: App-Konto oder lokaler Zugang |
| Raumregler, Klimageräte, Wallboxen, Warmwasserbereiter (WDDW2) | nein: App-Konto |

Die Tabelle kommt aus denselben Daten wie der Einrichtungsdialog. Ein Eintrag
kann beide Cloud-Zugänge haben: das App-Konto für Raumregler, Klimageräte oder
Wallboxen und die Open Web API für ein K30/K40. Jede Anlage nutzt trotzdem nur
einen Cloud-Zugang, und ein Gateway gehört nur zu einem Eintrag. K30 und K40
bieten dieselben Einstellungen; die Entwickler-Doku listet die Unterschiede der
beiden Spezifikationen
([K30 und K40](architecture.md#k30-and-k40-in-the-open-web-api)).

### Wie oft die Werte aktualisiert werden

| | Standard | Cloud-schonend |
| --- | --- | --- |
| Open Web API allein: Hauptwerte | etwa alle 15 Minuten | etwa alle 30 Minuten |
| Open Web API allein: langsamere Werte und Einstellungen | etwa alle 60 Minuten | etwa alle 120 Minuten |
| Mit lokalem Zugang: Werte | wie mit dem lokalen Zugang | wie mit dem lokalen Zugang |
| Mit lokalem Zugang: Einstellungen der Open Web API | etwa alle 30 Minuten | etwa alle 60 Minuten |

Den Abfragetakt (**Standard** oder **Cloud-schonend**) stellst du in den
Einstellungen des Zugangs ein. Eine selbst gestartete Aktualisierung ersetzt
die nächste reguläre Abfrage und braucht keine zusätzlichen Anfragen.
Aufzeichnungen (der Verlauf von Energie und Temperaturen) werden einmal am Tag
gelesen.

### Anfragen des Tages

Jedes Gateway nimmt über die Open Web API nur eine begrenzte Zahl von Anfragen
am Tag an; die Spezifikation des Herstellers nennt 1.000 Anfragen in 24
Stunden. Andere Programme mit eigenem Open-Web-API-Schlüssel am selben Gateway
zählen mit. Die Integration plant mit höchstens 60 % davon, wenn sie die Open
Web API allein nutzt, und mit 25 % zusammen mit dem lokalen Zugang; so behalten
andere Programme ihren Teil.

Sind nur noch wenige Anfragen des Tages frei, etwa weil andere Programme viele
verbrauchen, werden die Werte zeitweise seltener aktualisiert. Unter 30 % frei
kommen die Hauptwerte nur jedes zweite Mal, eine selbst gestartete
Aktualisierung liest nur die Einstellungen, und die Aufzeichnungen warten.
Unter 15 % frei kommen die Hauptwerte jedes dritte Mal (mit lokalem Zugang
kommen die Werte dann nur noch lokal) und die Einstellungen höchstens einmal
in der Stunde. Unter 5 % frei wird nichts gelesen, bis wieder Anfragen frei
sind. Der gewohnte Takt kommt von selbst zurück. Bei einer großen Anlage mit
vielen Werten legt die Integration außerdem beim Start längere Abstände fest,
in Schritten von fünf Minuten bis zum Vierfachen der Tabelle oben (zum
Beispiel Hauptwerte alle 20 Minuten), damit sie in ihrem Anteil bleibt. Der
Abfragetakt
**Cloud-schonend** braucht etwa die Hälfte der Anfragen. Sind die Anfragen des
Tages verbraucht, antwortet das Gateway mit einer Pause; die Integration wartet
bis zu der Zeit, die das Gateway nennt, und macht dann von selbst weiter
([Cloud-Pausen](cloud-pauses.md)).

### Einstellungen, die du ändern kannst

Bis zu 10 Einstellungen, je nach Anlage. Eine Anlage, die eine Einstellung
nicht hat, antwortet, dass sie sie nicht kennt; dann gibt es dafür kein
Bedienelement. Die Spezifikation des Herstellers legt fest, wie oft sich jede
Einstellung ändern lässt:

| Einstellung | Höchstens |
| --- | --- |
| Warmwasser: Extra-Warmwasser | 2 Änderungen in 8 Stunden |
| Warmwasser: Dauer des Extra-Warmwassers | 2 Änderungen in 30 Minuten |
| Warmwasser: Betriebsart | 2 Änderungen in 2 Stunden |
| Heizkreis: Betriebsart | 2 Änderungen in 2 Stunden |
| Heizkreis: Betriebsart Kühlen | 2 Änderungen in 2 Stunden |
| Heizkreis: manueller Raumsollwert | 10 Änderungen in 2,5 Stunden |
| Heizkreis: Sommer/Winter-Schwelle | 2 Änderungen in 24 Stunden |
| Heizkreis: Sommer/Winter-Umschaltung | 2 Änderungen in 24 Stunden |
| Zuheizer: Betriebsart | 1 Änderung pro Stunde |
| Abwesenheit | 2 Änderungen in 30 Minuten |

Die Integration zählt nichts im Voraus; die Tabelle dient der Orientierung.
Jede Änderung wird einmal gesendet und nach etwa 3 und 10 Sekunden nachgelesen;
sie wird nie von selbst wiederholt. Erst wenn das Gateway meldet, dass für eine
Einstellung keine Änderung mehr übrig ist, sendet die Integration für diese
Einstellung bis zu der genannten Zeit keine Änderung. Das Bedienelement zeigt
dann **nächste Änderung ab** und die Uhrzeit.

Eine Einstellung, die die Open Web API nur zum Lesen anbietet, bleibt sichtbar,
ist aber gesperrt über diesen Zugang, zum Beispiel die maximale
Vorlauftemperatur und die Einstellungen eines variablen Tarifs. Ein Heizkreis
in der Betriebsart Automatik zeigt seinen Zielwert, eine Änderung wird mit
einer Meldung abgelehnt. Unter der Open Web API bietet das Thermostat kein
**Aus** an, weil der Wert fehlt, den Home Assistant vor dem Ausschalten prüft.
Der Warmwasserbereiter ändert seine Betriebsart und das Extra-Warmwasser; seine
Solltemperatur wird gezeigt, ist aber nicht änderbar.

Ein Wert, den die Open Web API gar nicht anbietet, ist unter der Open Web API
nicht verfügbar, zum Beispiel Zeitprogramme, Urlaube, Heiz- und
Absenktemperatur, der Boost- und der Fenster-offen-Schalter eines Heizkreises,
die Startschwellen, die Solltemperatur des Extra-Warmwassers und die thermische
Desinfektion des Warmwassers, die Saisonumschaltung, die Einstellungen des
Flüstermodus und der Status des Kompressors (Zustand des Flüstermodus,
verbleibende Boost-Zeit und Fenster-offen-Zustand bleiben). Dasselbe gilt für
einen Wert, den die Open Web API zwar nennt, den dein Gateway aber ablehnt.
Diese Entitäten behalten Entitäts-ID und Verlauf, und aus solchen Werten
entsteht kein berechneter Wert. Liefert der lokale Zugang eines K40 einen Wert,
zeigt er ihn weiter; mit dem App-Konto wird alles wie vorher gezeigt. Einen
abgelehnten Wert fragt die Integration einmal am Tag neu; sobald das Gateway
ihn liefert, zeigt die Entität ihn ohne Neustart.

<!-- Die Liste der Entitäten, die unter der Open Web API nicht verfügbar sind,
     folgt hier, sobald ihre Form entschieden ist. -->

Mit einem Schlüssel, der nur „Read only“ hat, zeigen die Bedienelemente ihre
Werte. Nach der ersten abgelehnten Änderung sind sie gesperrt über diesen
Zugang; ein Schlüssel mit „Read & write“ macht sie wieder änderbar.

### Fehlerbilder

| Was du siehst | Ursache | Was hilft |
| --- | --- | --- |
| **Das Entwicklerportal nimmt diesen Schlüssel nicht an** (Einrichtung) oder **Open Web API: neuer Schlüssel nötig** (später) | Der Schlüssel ist unvollständig, widerrufen oder abgelaufen. | Neuen Schlüssel anlegen und eingeben ([Schlüssel erneuern](#schlüssel-erneuern)). |
| **Dieser Schlüssel erreicht kein K30/K30RF- oder K40/K40RF-Gateway** | Das Konto des Schlüssels hat kein solches Gateway, oder der Schlüssel wurde mit einer anderen SingleKey ID angelegt als der der Heizungs-App. | Die Anlage in der Heizungs-App prüfen; im Portal mit derselben SingleKey ID anmelden. |
| **Dieser Schlüssel erreicht keines der Gateways dieses Zugangs** | Der neue Schlüssel gehört zu einem anderen Konto als der bisherige. | Im Portal den Menüpunkt „Gateways“ prüfen; den Schlüssel mit derselben SingleKey ID anlegen. |
| **Zu oft in kurzer Zeit geprüft** oder **Das Entwicklerportal verlangt eine Pause** | Mehrere Prüfungen eines Schlüssels in kurzer Zeit. | Nach der genannten Zeit erneut versuchen. |
| Werte pausieren eine Weile | Die Anfragen des Tages des Gateways sind verbraucht. | Warten; **Cloud-schonend** wählen; andere Programme mit Schlüssel am selben Gateway prüfen. |
| Ein Bedienelement ist gesperrt über diesen Zugang | Ein Schlüssel mit „Read only“ oder eine Einstellung, die die Open Web API nur zum Lesen anbietet. | Ein Schlüssel mit „Read & write“; für andere Einstellungen das App-Konto. |
| Eine Entität ist unter der Open Web API nicht verfügbar | Die Open Web API bietet diesen Wert nicht an, oder dein Gateway lehnt ihn ab. Einen abgelehnten Wert fragt die Integration einmal am Tag neu. | Das App-Konto; bei einem K40 der lokale Zugang, wenn er den Wert liefert. |
| **nächste Änderung ab** und eine Uhrzeit | Für diese Einstellung ist vorerst keine Änderung mehr übrig. | Nach dieser Zeit ändern. |
| Das Gateway lässt sich nicht nutzen | Die Open Web API lehnt dieses Gateway ab (zum Beispiel ein iCom-Gateway). | Das App-Konto oder der lokale Zugang. |

Die Diagnose zeigt die Anfragen des Tages, die Pausen und die Fehler je
Kategorie, ohne den Schlüssel ([Diagnose](diagnostics.de.md#open-web-api)).

### HA-Sicherungen enthalten den Schlüssel

Home Assistant speichert den Schlüssel wie ein Passwort im
Konfigurationseintrag. Jede Sicherung von Home Assistant enthält ihn deshalb,
so wie sie die übrigen Zugangsdaten enthält. Halte deine Sicherungen privat.

Ist eine Sicherung oder der Schlüssel anderen bekannt geworden: Widerrufe den
Schlüssel sofort im Portal ([Schlüssel widerrufen](#schlüssel-widerrufen)),
lege einen neuen an und gib ihn in Home Assistant ein. Sobald der alte
Schlüssel widerrufen ist, fragt der Eintrag von selbst nach dem neuen. Der
Schlüssel steht nie im Log und nie in der Diagnose.

### Zum App-Konto wechseln

Jede Anlage nutzt einen Cloud-Zugang. Um eine Anlage zwischen der Open Web API
und dem App-Konto umzuziehen, öffne **Konfigurieren → Verbindungen →** den
Zugang, dann *Cloud-Zugang einer Anlage ändern*. Wähle die Anlage und die
neue Art des Zugangs, melde dich an oder gib den Schlüssel ein, und lies die
Seite *Was sich ändert*: welche Bedienelemente änderbar oder gesperrt werden
oder ihre Quelle verlieren, wie oft die Werte vorher und nachher aktualisiert
werden und welche Einstellungen Grenzen haben. Bestätige mit
*Jetzt wechseln*. Entitäten, Entitäts-IDs, Verlauf und Automationen bleiben.
Es wechselt immer eine Anlage.

Bedient der bisherige Zugang danach nichts mehr, bietet die Bestätigung auch an,
ihn aus Home Assistant zu entfernen. Brauchst du einen Schlüssel nicht mehr,
widerrufe ihn im Portal. Zeigt der neue Zugang innerhalb einer Stunde keine
Werte, sagt ein Hinweis das.

### Zurück zu einer älteren Version

Eine ältere Version der Integration kennt die Open Web API nicht. Bevor du eine
ältere Version installierst, stelle jede Anlage, die die Open Web API nutzt,
auf das App-Konto zurück und lege eine Sicherung an. Sonst zeigt eine solche
Anlage in der älteren Version keine Werte, und das Log meldet, dass die
Konfiguration von einer neueren Version gespeichert wurde. Die Seite
[Aktualisieren](setup.de.md#aktualisieren) zeigt, wie du eine andere Version
installierst.
