# Welcher Zugang passt zu mir?

Home Assistant erreicht deine Anlage über die Hersteller-Cloud, über dein
Heimnetz oder über beides. Diese Seite hilft bei der Wahl; sie stellt dieselben
drei Fragen wie der Einrichtungsdialog (**Unsicher, welcher Zugang? Hier
klicken**) und gibt dieselbe Empfehlung.

![Home Assistant erreicht das Gateway über die Hersteller-Cloud (App-Konto oder Open Web API) oder direkt im Heimnetz (lokaler Zugang).](images/access-overview.de.svg)

<!-- component -->

## Die Zugänge

- **App-Konto (SingleKey ID):** meldet sich über die Hersteller-Cloud mit dem
  Konto deiner Heizungs-App an. Bedienung, Zeitprogramme, Urlaube und
  Systeminformationen; funktioniert mit jedem Gateway und Gerät, das die
  Heizungs-App zeigt. Es braucht die Anlage in der Heizungs-App und das
  Internet.
- **Open Web API:** meldet sich über die Hersteller-Cloud mit einem eigenen
  Schlüssel aus dem Entwicklerportal des Herstellers an, unabhängig von der
  App-Anmeldung. Ändert bis zu 10 Haupteinstellungen. Nur K30/K30RF (MX300) und
  K40/K40RF (MX400); die Anlage muss auch in der Heizungs-App sein. Werte etwa
  alle 15 Minuten, keine Zeitprogramme und keine Urlaube; alle Programme mit
  eigenem Schlüssel am selben Gateway teilen sich seine Anfragen des Tages
  ([Open Web API](open-web-api.de.md#open-web-api-grenzen-schlüssel-erneuern-fehlerbilder)).
- **Lokaler Zugang:** liest im Heimnetz, ohne die Hersteller-Cloud.
  Aktualisiert viele Werte häufiger und ergänzt technische Werte. Nur mit
  K40/K40RF (MX400) und iCom; meist nur Anzeigen (ein iCom-Gateway lässt sich
  darüber auch bedienen). Keine Zeitprogramme und keine Urlaube
  ([lokaler Zugang](operation-without-cloud.de.md)).

Jede Anlage nutzt höchstens einen Cloud-Zugang, allein oder zusammen mit dem
lokalen Zugang. Das ergibt fünf Wege: **App-Konto und lokaler Zugang**, **Open
Web API und lokaler Zugang**, **App-Konto**, **Open Web API** und **nur
lokaler Zugang**.

## Drei Fragen

1. **Welches Gerät verbindet die Anlage mit dem Internet?** K40 oder K40RF
   (MX400), K30 oder K30RF (MX300), K21 oder K21RF, ein iCom-Gateway (zum
   Beispiel KM200, IP inside, MB LAN 2 oder IP-Modul) oder weiß ich nicht. Der
   Modellname steht auf dem Gerät selbst.
2. **Ist die Anlage in der Heizungs-App?** Ja oder nein.
3. **Ist die Anlage im selben Heimnetz wie Home Assistant?** Ja, nein oder weiß
   ich nicht. Das zählt nur bei einem Gateway mit lokalem Zugang.

Eine optionale vierte Frage lautet, wie sich Home Assistant bei der
Hersteller-Cloud anmelden soll: mit dem App-Konto, mit einem eigenen Schlüssel
oder gar nicht. Beide Cloud-Wege brauchen eine SingleKey ID. Die Antwort ändert
nur die Reihenfolge der Alternativen, nie die Empfehlung.

## Die Empfehlung

| Gerät | In der Heizungs-App | Im selben Heimnetz | Empfehlung | Alternativen |
| --- | --- | --- | --- | --- |
| K40/K40RF (MX400) | ja | ja | **App-Konto und lokaler Zugang** | Open Web API und lokaler Zugang; nur lokaler Zugang |
| K40/K40RF (MX400) | ja | nein oder weiß ich nicht | **App-Konto** | Open Web API |
| K40/K40RF (MX400) | nein | ja | **nur lokaler Zugang**; für die Bedienung über die Cloud zuerst die Anlage in der Heizungs-App registrieren | – |
| K40/K40RF (MX400) | nein | nein oder weiß ich nicht | **App-Konto**, nachdem du die Anlage in der Heizungs-App registriert hast | – |
| K30/K30RF (MX300) | ja | beliebig | **App-Konto** | Open Web API |
| K30/K30RF (MX300) | nein | beliebig | **App-Konto**, nachdem du die Anlage in der Heizungs-App registriert hast | – |
| K21/K21RF | ja | beliebig | **App-Konto** | – |
| K21/K21RF | nein | beliebig | **App-Konto**, nachdem du die Anlage in der Heizungs-App registriert hast | – |
| iCom | ja | ja | **App-Konto und lokaler Zugang** | nur lokaler Zugang |
| iCom | ja | nein oder weiß ich nicht | **App-Konto** | – |
| iCom | nein | ja | **nur lokaler Zugang** | – |
| iCom | nein | nein oder weiß ich nicht | **App-Konto**, nachdem du die Anlage in der Heizungs-App registriert hast | – |
| Weiß ich nicht | beliebig | beliebig | **App-Konto**; es funktioniert mit jedem Gateway | – |

Die Open Web API ist nie die erste Empfehlung: Das App-Konto bietet für
dieselben Anlagen mehr. Sie ist eine Alternative für ein K30 oder K40, zum
Beispiel wenn du einen eigenen Schlüssel bevorzugst oder neben dem lokalen
Zugang einen zweiten Weg möchtest.

## Was jedes Gateway kann

| Gerät | Nur lokaler Zugang | App-Konto und lokaler Zugang | Open Web API und lokaler Zugang | App-Konto | Open Web API |
| --- | --- | --- | --- | --- | --- |
| K40/K40RF (MX400) | ja (nur lesen) | ja | ja | ja | ja |
| K30/K30RF (MX300) | nein | nein | nein | ja | ja |
| K21/K21RF | nein | nein | nein | ja | nein |
| iCom | ja | ja | nein | ja | nein |
| Weitere Geräte der App (Klimageräte, Wallboxen, Raumregler, Warmwasserbereiter WDDW2) | nein | nein | nein | ja | nein |

Dieselbe Tabelle entscheidet, welche Wege der Einrichtungsdialog anbietet; die
Seite der unterstützten Systeme zeigt sie je Gateway
([Unterstützte Systeme im Überblick](compatibility.de.md#unterstützte-systeme-im-überblick)).

## Einrichten

- App-Konto: [Integration hinzufügen](setup.de.md#integration-hinzufügen) und
  [Mit SingleKey ID anmelden](setup.de.md#mit-singlekey-id-anmelden).
- Open Web API: [Schlüssel für die Open Web API holen](open-web-api.de.md#schlüssel-für-die-open-web-api-holen).
- Lokaler Zugang: [K40](setup.de.md#lokalen-zugang-einrichten) oder
  [iCom](icom-local-access.de.md).
- Später wechseln: Jede Anlage kann ihren Cloud-Zugang jederzeit ändern, ohne
  Entitäten, Verlauf oder Automationen zu verlieren
  ([Quellenauswahl](source-selection.de.md)).
