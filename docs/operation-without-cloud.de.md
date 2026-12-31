# Cloud-Zugang, lokaler Zugang und Betrieb ohne Cloud

## Kurz gesagt

Eine Anlage lässt sich auf zwei Wegen verbinden:

- **Cloud-Zugang:** über die Hersteller-Cloud, in einer von zwei Arten. Das
  **App-Konto (SingleKey ID)**, die Anmeldung deiner Heizungs-App, zeigt die
  Werte der Anlage und lässt dich sie bedienen: Betriebsarten, Sollwerte,
  Warmwasser, Zeitprogramme und Urlaube. Die **Open Web API** (nur K30/K30RF
  und K40/K40RF) nutzt einen eigenen Schlüssel aus dem Entwicklerportal des
  Herstellers; sie liest seltener und ändert bis zu 10 Haupteinstellungen
  ([Open Web API](open-web-api.de.md#open-web-api-grenzen-schlüssel-erneuern-fehlerbilder)).
  Jede Anlage nutzt höchstens einen Cloud-Zugang.
- **Lokaler Zugang** (K40/K40RF- und iCom-Gateways): eine direkte Verbindung
  zum Gateway in deinem Heimnetz. Bei einem K40/K40RF **liest er nur**; ein
  iCom-Gateway nimmt darüber auch Änderungen seiner Bedienelemente an. Er
  aktualisiert viele Werte häufiger und kann technische Werte ergänzen, die die
  Cloud nicht bietet, zum Beispiel aus dem Kältekreis oder von Pumpen.

Empfohlen ist, **beide** zu nutzen. Ein Wert, den beide liefern, wird einmal
angezeigt. Läuft die Cloud, kommt er vom lokalen Zugang, solange dessen Wert
aktuell ist und **Lokale Werte für vorhandene Entitäten** eingeschaltet ist;
sonst von der Cloud. Die Option ist standardmäßig eingeschaltet, wenn eine
Anlage ihren ersten lokalen Zugang bekommt und wenn eine nur mit lokalem Zugang
eingerichtete Anlage zur Cloud hinzukommt; eine vorher gespeicherte Auswahl
bleibt. Bei einer Anlage mit iCom-Zugang ist sie eingeschaltet, solange keine
Auswahl gespeichert ist, auch bei einem Zugang, der mit einer früheren Version
eingerichtet wurde. Alles, was du änderst, wird über die Cloud gesendet. Ein
iCom-Gateway ist die Ausnahme: Seine Änderungen nehmen denselben Weg wie seine
Werte, und der andere Weg übernimmt, wenn der erste sie nicht annehmen kann
([Schreiben](icom-local-access.de.md#schreiben)).

Mit **Open Web API und lokalem Zugang** (K40/K40RF) kommen die Werte vom
lokalen Zugang, und bis zu 10 Einstellungen werden über die Open Web API
geändert; Zeitprogramme, Urlaube und die übrigen Einstellungen lassen sich
darüber nicht ändern ([Einstellungen, die du ändern
kannst](open-web-api.de.md#einstellungen-die-du-ändern-kannst) sagt, welche
davon sichtbar bleiben).

Ohne die Cloud (ausgeschaltet, neue Anmeldung nötig, pausiert, durch ein
Ratenlimit begrenzt oder nicht erreichbar) zeigt eine Anlage mit lokalem Zugang
ihre Werte immer vom lokalen Zugang, egal ob die Option ein- oder ausgeschaltet
ist, und zwar **nur lesend**: Es gibt keine Bedienung, keine Zeitprogramme und
keine Urlaube. Ein iCom-Gateway behält seine Bedienung (nicht Zeitprogramme und
Urlaube) über den lokalen Zugang, solange dieser bereit ist
([Schreiben](icom-local-access.de.md#schreiben)). Ist der Cloud-Zugang
ausgeschaltet oder entfernt, wird ein iCom-Gateway mit eingeschaltetem lokalem
Zugang vollständig darüber gelesen und bedient, wie [ohne
Cloud-Konto](icom-local-access.de.md#ohne-cloud-konto); ist er nur
ausgeschaltet, bleibt die Anmeldung für den Rückweg gespeichert. Kommt die Cloud
zurück, übernimmt sie dieselben Entitäten; Entitäts-IDs und Verlauf bleiben
erhalten. Das gilt für beide Arten des Cloud-Zugangs: Mit Open Web API und
lokalem Zugang laufen die Werte vom lokalen Zugang weiter, während die Open Web
API pausiert (zum Beispiel, wenn die Anfragen des Tages verbraucht sind) oder
einen neuen Schlüssel braucht, und ihre Einstellungen lassen sich erst wieder
ändern, wenn sie antwortet ([Fehlerbilder](open-web-api.de.md#fehlerbilder)).

| Was du tust | Was du bekommst |
| --- | --- |
| Mit Cloud- und lokalem Zugang einrichten | volle Bedienung, häufig aktualisierte Werte |
| Mit Open Web API und lokalem Zugang einrichten (K40/K40RF) | Werte vom lokalen Zugang, bis zu 10 Einstellungen über die Open Web API |
| Nur mit lokalem Zugang einrichten | nur Werte, keine Bedienung (ein iCom-Gateway: die Entitäten und die Bedienung einer Cloud-Anlage, über seinen lokalen Zugang, [ohne Cloud-Konto](icom-local-access.de.md#ohne-cloud-konto)) |
| Den Cloud-Zugang ausschalten | lokale Werte laufen weiter, keine Bedienung (ein iCom-Gateway mit eingeschaltetem lokalem Zugang: volle Bedienung darüber, die Anmeldung bleibt gespeichert) |
| Den Cloud-Zugang entfernen | lokale Werte laufen weiter, keine Bedienung (ein iCom-Gateway mit eingeschaltetem lokalem Zugang: volle Bedienung darüber) |
| Den Cloud-Zugang später hinzufügen | dieselbe Anlage bekommt ihre Bedienung, Entitäten und Verlauf bleiben |
| Den Cloud-Zugang einer Anlage ändern | App-Konto und Open Web API tauschen; Entitäten, Entitäts-IDs, Verlauf und Automationen bleiben ([zum App-Konto wechseln](open-web-api.de.md#zum-app-konto-wechseln)) |

## Details

| Situation | Wo es beschrieben ist |
| --- | --- |
| Wie die Quelle eines Werts gewählt wird, wenn beide ihn liefern | [Quellenauswahl](source-selection.de.md#regeln) |
| Cloud-Zugang ausgeschaltet, Anmeldung erforderlich oder keine Antwort | [wenn die Cloud ausfällt](source-selection.de.md#wenn-die-cloud-stoppt) |
| Eine nur mit lokalem Zugang eingerichtete Anlage | [nur lokaler Zugang](source-selection.de.md#eine-nur-mit-lokalem-zugang-eingerichtete-anlage) |
| Den Cloud-Zugang später hinzufügen | [Cloud später hinzufügen](source-selection.de.md#die-cloud-später-hinzufügen) |
| Grenzen und Fehlerbilder der Open Web API | [Open Web API](open-web-api.de.md#open-web-api-grenzen-schlüssel-erneuern-fehlerbilder) |
| Den Cloud-Zugang entfernen | [Cloud-Zugang entfernen](source-selection.de.md#den-cloud-zugang-entfernen) |
| Längere Zeit ohne Cloud | [mehr als 30 Tage ohne Cloud](source-selection.de.md#länger-als-30-tage-ohne-cloud) |
| Werte, die nur der lokale Zugang liefert | [Entitäten](entities.de.md#werte-die-nur-der-lokale-zugang-liefert) |
| Störungen aus der lokalen Fehlerliste | [Störungen](faults.de.md) |
| Den lokalen Zugang einrichten | [Einrichtung](setup.de.md), [Dialoge der lokalen Einrichtung](local-setup-dialogs.md) |
| Welche Gateways und welche Firmware der lokale Zugang unterstützt | [Kompatibilität](compatibility.de.md) |

## Ohne Cloud, etwas genauer

- **Angezeigt:** aktuelle lokale Werte, Zähler, die beim zuletzt angezeigten
  Stand weiterzählen (nie rückwärts; nur mit lokalem Zugang beginnt ein Zähler
  bei seinem ersten lokalen Wert), und die Störungen, die die lokale Fehlerliste
  des Gateways meldet, mit ihrer Glocken-Benachrichtigung (dieselbe
  Benachrichtigungseinstellung wie mit der Cloud).
- **Nicht verfügbar:** jede Bedienung (Betriebsarten, Sollwerte, Warmwasser,
  Extra-Warmwasser; außer bei einem iCom-Gateway, siehe oben), Zeitprogramme,
  Urlaube, Benachrichtigungen, die nur die Cloud sendet, und Werte, die nur die
  Cloud liefert. Einige Zustandstexte können fehlen, wenn die lokale Antwort
  ihre erlaubten Werte nicht auflistet.
- **Nie als Entitäten angezeigt:** Kennungen, Adressen, Namen und Netzwerkdaten
  des Gateways.
- **Anfragen:** Das Anzeigen der lokalen Werte sendet nichts an die Cloud. Ein
  eingeschalteter Cloud-Zugang, der sich nicht anmelden kann oder keine Antwort
  bekommt, versucht es weiter wie bisher.
