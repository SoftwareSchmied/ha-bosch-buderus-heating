# Häufige Fragen

## Nefit Easy, ELM Touch oder Vulcano ControlConnect: was funktioniert?

Diese Thermostate verbinden sich über eine eigene, ältere Verbindung (XMPP).
Die Integration meldet sich bei der Cloud der aktuellen Apps an und hat keine
XMPP-Verbindung, daher erreicht ihr Cloud-Zugang sie nicht. Hat deine Anlage
ein iCom-Gateway mit lokaler Weboberfläche, etwa ein KM200, IP inside oder das
IVT/Bosch-IP-Modul, kannst du dieses Gateway lokal verbinden, auch ohne
Cloud-Konto. Siehe [weitere
Marken](systems/brands.de.md#nefit-easy-elm-touch-und-vulcano-controlconnect).

## Welches App-Konto brauche ich?

Die SingleKey ID der App, mit der deine Anlage verbunden ist: MyBuderus (in der
Einrichtung Buderus wählen), HomeCom Easy, auch für Junkers, Nefit, Worcester,
Vulcano und e.l.m. leblanc (Bosch wählen), oder IVT Anywhere II (Bosch wählen).
Raumregler nutzen EasyControl (Bosch) oder MyMode (Buderus). Für nur lokalen
Zugang brauchst du kein Konto. Siehe [mit SingleKey ID
anmelden](setup.de.md#sign-in-with-singlekey-id).

## Funktioniert es ohne Cloud?

Ja, mit einem lokalen Zugang im Heimnetz. Ein K40/K40RF-Gateway (Firmware 15.00.01
oder neuer) wird dann gelesen, ohne Bedienung. Ein iCom-Gateway wie das KM200
wird vollständig gelesen und über seinen lokalen Zugang bedient. Mit beiden
Zugängen laufen die lokalen Werte weiter, wenn die Cloud nicht erreichbar ist,
und die Cloud übernimmt dieselben Entitäten, sobald sie zurück ist. Siehe
[Betrieb ohne Cloud](operation-without-cloud.de.md).

## Was ist die Open Web API?

Ein zweiter Cloud-Zugang für Gateways K30/K30RF (MX300) und K40/K40RF (MX400):
Home Assistant meldet sich mit einem eigenen Schlüssel aus dem Entwicklerportal
des Herstellers statt mit dem App-Konto bei der Hersteller-Cloud an. Sie ändert
bis zu 10 Haupteinstellungen und bietet keine Zeitprogramme und keine Urlaube.
Andere Gateways und Geräte nutzen das App-Konto. Siehe [Open Web
API](open-web-api.de.md#open-web-api-grenzen-schlüssel-erneuern-fehlerbilder).

## Welchen Zugang soll ich wählen?

Die Seite [Welcher Zugang passt zu mir?](access-guide.de.md) stellt dieselben
drei Fragen wie der Einrichtungsdialog (**Unsicher, welcher Zugang? Hier
klicken**) und gibt eine Empfehlung für dein Gateway ([die
Empfehlung](access-guide.de.md#die-empfehlung)).

## Kann ich ohne Verlust zwischen App-Konto und Open Web API wechseln?

Ja. Jede Anlage nutzt einen Cloud-Zugang und kann ihn unter **Konfigurieren →
Verbindungen** ändern; Entitäten, Entity-IDs, Verlauf und Automationen bleiben.
Siehe [zum App-Konto wechseln](open-web-api.de.md#zum-app-konto-wechseln).

## Enthält eine Sicherung von Home Assistant den Schlüssel?

Ja. Home Assistant speichert den Schlüssel wie ein Passwort im
Konfigurationseintrag, daher enthält ihn jede Sicherung. Ist eine Sicherung in
fremde Hände geraten, widerrufe den Schlüssel im Entwicklerportal und gib einen
neuen ein. Siehe [HA-Sicherungen enthalten den
Schlüssel](open-web-api.de.md#ha-sicherungen-enthalten-den-schlüssel).

## Warum aktualisieren sich die Werte mit der Open Web API seltener?

Alle Programme mit eigenem Schlüssel am selben Gateway teilen sich seine
Anfragen des Tages. Die Integration liest die Hauptwerte deshalb etwa alle 15
Minuten und nutzt nur einen Teil dieser Anfragen. Siehe [wie oft die Werte
aktualisiert werden](open-web-api.de.md#wie-oft-die-werte-aktualisiert-werden)
und [Anfragen des Tages](open-web-api.de.md#anfragen-des-tages).

## Kann ich zu einer älteren Version zurück?

Ja, aber eine ältere Version kennt die Open Web API nicht. Stelle vorher jede
Anlage, die sie nutzt, auf das App-Konto zurück und mach eine Sicherung. Siehe
[zurück zu einer älteren
Version](open-web-api.de.md#zurück-zu-einer-älteren-version).

## Wird mein Gateway unterstützt?

Die Internetmodule MX300 und MX400 und die Gateways K30/K30RF und K40/K40RF
funktionieren über die Cloud (App-Konto oder Open Web API), K40/K40RF auch
lokal. Die iCom-Gateways KM200,
KM100, KM50, IP inside, MB LAN 2/LANi und das IVT/Bosch-IP-Modul funktionieren
über die Cloud und lokal. Raumregler der Plattform RRC 2.0 (TC100.2, CT200)
funktionieren über die Cloud. Siehe [unterstützte
Systeme](compatibility.de.md) und [bestätigte
Installationen](confirmed-installations.de.md).

## Ist es sicher, Einstellungen aus Home Assistant zu ändern?

Vor einer Änderung prüft die Integration erneut, ob die Einstellung schreibbar
ist und der Wert innerhalb der Grenzen liegt, die die Anlage gerade meldet. Sie
sendet die Änderung einmal, wiederholt sie nie blind und meldet sie erst als
erledigt, wenn ein eigenes Zurücklesen sie bestätigt. Von sich aus ändert sie
nichts; Schreibvorgänge starten nur durch dich oder deine Automationen. Siehe
[Heizungsbedienung](heating-controls.md).

## Warum sehe ich einen bestimmten Wert nicht?

Entitäten folgen dem, was deine Anlage meldet; ein Wert, den die Anlage nicht
meldet, bekommt keine Entität. Installateur-Einstellungen sowie technische und
identifizierende Werte gibt es, sie sind aber standardmäßig deaktiviert;
aktiviere sie auf der Geräteseite. Nach einem Firmware-Update oder einer
Änderung der Anlage nutze **Konfigurieren → Anlage neu durchsuchen**. Manche
Werte kommen nur über den lokalen Zugang. Siehe
[Entitätenkatalog](entities.de.md).

## Funktioniert es mit dem Energie-Dashboard?

Ja. Trage den Strom der Wärmepumpe als einzelnes Gerät ein und das Gas eines
Kessels als eine Gasquelle. Die eigenen Aufzeichnungen der Wärmepumpe lassen
sich auch in die Langzeitstatistik übernehmen; verwende entweder diese oder die
Zähler-Entitäten, nicht beides. Siehe
[Energie-Dashboard](entities.de.md#energy-dashboard) und
[Anlagenaufzeichnung](recordings.de.md).

## Marketplace oder HACS?

Ab Home Assistant 2026.11 installierst du die Integration aus dem eingebauten
Marketplace; Home Assistant 2026.5 bis 2026.10 nutzt weiter HACS. Beide
verwenden denselben Katalog und dieselben Versionen, und ein Update von Home
Assistant auf 2026.11 verschiebt eine Installation aus HACS automatisch in den
Marketplace. Siehe [Installation](setup.de.md).

## Belastet es die Cloud?

Die Anfragen werden gebündelt und laufen in festen Abständen. Das Profil **Standard**
liest Betriebswerte jede Minute, Einstellungen und Energiewerte alle 5 Minuten
und langsamere Informationen alle 15 Minuten; **Cloud-schonend** verdoppelt
diese Abstände. Bei einem Anfragelimit pausieren die Cloud-Anfragen so lange,
wie die Cloud verlangt, mindestens eine Minute, auch über einen Neustart
hinweg. Siehe [Cloud-Pausen](cloud-pauses.md) und [das
Abfrageprofil](dialogs.de.md#abfrageprofil-der-cloud). Diese Abstände gelten
für das App-Konto; die Open Web API liest seltener ([wie oft die Werte
aktualisiert werden](open-web-api.de.md#wie-oft-die-werte-aktualisiert-werden)).

## Wo werden die Störungscodes erklärt?

Geprüfte Codes bekommen in den Störungsentitäten eine kurze Zusammenfassung.
Andere Codes tragen einen Link zur offiziellen Fehlercode-Suche; die
Installations- und Wartungsanleitung deines Geräts enthält die vollständige
Liste, und maßgeblich bleibt die Anzeige am Gerät. Siehe [Störungen und
Meldungen](faults.de.md).

## Bosch-Smart-Home-Thermostate verändern meinen Kessel. Was zeigt Home Assistant?

Komfortwärme und Energiesparfunktion von Bosch Smart Home ändern den
vorübergehenden Raum-Sollwert von Heizkreis 1, angezeigt als Sensor **Heizkreis
1 – Vorübergehender Raum-Sollwert**; -1 bedeutet, dass das Zeitprogramm gilt.
Sie wirken nur, solange der Kreis seinem Zeitprogramm folgt, lass ihn also auf
Automatik. Siehe [Bosch-Smart-Home-Thermostate](bosch-smart-home.de.md).

## Ist es eine offizielle Integration?

Nein. Es ist ein unabhängiges Community-Projekt unter der MIT-Lizenz, nicht
verbunden mit, unterstützt oder befürwortet von Bosch, Buderus, Bosch Home
Comfort oder Home Assistant. Namen und Marken dienen nur dazu, die
Kompatibilität zu beschreiben.
