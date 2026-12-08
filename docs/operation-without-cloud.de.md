# Cloud-Zugang, lokaler Zugang und Betrieb ohne Cloud

## Kurz gesagt

Eine Anlage lässt sich auf zwei Wegen verbinden:

- **Cloud-Zugang:** die Anmeldung deiner Heizungs-App. Er zeigt die Werte der
  Anlage und lässt dich sie bedienen: Betriebsarten, Sollwerte, Warmwasser,
  Zeitprogramme und Urlaube.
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
erhalten.

| Was du tust | Was du bekommst |
| --- | --- |
| Mit Cloud- und lokalem Zugang einrichten | volle Bedienung, häufig aktualisierte Werte |
| Nur mit lokalem Zugang einrichten | nur Werte, keine Bedienung (ein iCom-Gateway: die Entitäten und die Bedienung einer Cloud-Anlage, über seinen lokalen Zugang, [ohne Cloud-Konto](icom-local-access.de.md#ohne-cloud-konto)) |
| Den Cloud-Zugang ausschalten | lokale Werte laufen weiter, keine Bedienung (ein iCom-Gateway mit eingeschaltetem lokalem Zugang: volle Bedienung darüber, die Anmeldung bleibt gespeichert) |
| Den Cloud-Zugang entfernen | lokale Werte laufen weiter, keine Bedienung (ein iCom-Gateway mit eingeschaltetem lokalem Zugang: volle Bedienung darüber) |
| Den Cloud-Zugang später hinzufügen | dieselbe Anlage bekommt ihre Bedienung, Entitäten und Verlauf bleiben |

## Details

| Situation | Wo es beschrieben ist |
| --- | --- |
| Wie die Quelle eines Werts gewählt wird, wenn beide ihn liefern | [Quellenauswahl](source-selection.de.md#regeln) |
| Cloud-Zugang ausgeschaltet, Anmeldung erforderlich oder keine Antwort | [wenn die Cloud ausfällt](source-selection.de.md#wenn-die-cloud-stoppt) |
| Eine nur mit lokalem Zugang eingerichtete Anlage | [nur lokaler Zugang](source-selection.de.md#eine-nur-mit-lokalem-zugang-eingerichtete-anlage) |
| Den Cloud-Zugang später hinzufügen | [Cloud später hinzufügen](source-selection.de.md#die-cloud-später-hinzufügen) |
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
