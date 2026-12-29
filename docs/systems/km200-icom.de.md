# Buderus KM200 in Home Assistant: was funktioniert?

**Kurz gesagt:** Ja. Das KM200 und die anderen iCom-Gateways (KM100, KM50, IP
inside, MB LAN 2/LANi und das IVT/Bosch-IP-Modul) funktionieren über die Cloud
deiner App und über einen lokalen Zugang im Heimnetz, der die Anlage liest und
Änderungen annimmt. Kann ein Weg eine Änderung nicht annehmen, übernimmt der
andere, und ohne Cloud-Konto läuft die ganze Anlage allein über den lokalen
Zugang.

## Was du bekommst

| | Cloud | Lokal (Heimnetz) |
| --- | --- | --- |
| Werte: Temperaturen, Kreis- und Warmwasserstatus, Sollwerte, Modulation, Flamme, Druck, Energie- und Betriebszähler | ✓ | ✓ neben der Cloud; ohne Cloud-Konto die ganze Anlage |
| Bedienung: Heizkreise, Warmwasser, Zahlen, Auswahlen und Schalter | ✓ | ✓ |
| Urlaubszeiten, Zeitprogramme, Gateway-Uhr | ✓ | – (immer über die Cloud) |
| Störungen | ✓ | ✓ aus der eigenen Störungsliste des Gateways |
| Aufzeichnungen (Energieverlauf), Liste der Firmware-Updates | ✓ | – |

Solange **Lokale Werte für vorhandene Entitäten** eingeschaltet ist (Standard
bei einem iCom-Zugang), zeigt ein Wert, den beide liefern, den aktuellen
lokalen Wert, und eine Änderung geht zuerst über den lokalen Zugang, solange er
bereit ist. Jede Änderung wird direkt vorher gelesen, einmal gesendet und erst
als erledigt gemeldet, wenn ein späterer Wert den neuen Stand zeigt. Eine
Anlage, deren Cloud-Zugang ausgeschaltet ist, läuft vollständig über ihren
lokalen Zugang, mit Bedienung und Störungen.

## Was du brauchst

- Das Gateway-Passwort vom Aufkleber auf dem Gerät.
- Das private Passwort des Gateways (4 bis 16 Zeichen), festgelegt in der alten
  Geräte-App (zum Beispiel MyDevice, EasyRemote oder IVT Anywhere) mit dem
  Handy im selben WLAN wie das Gateway oder in der aktuellen App (HomeCom Easy,
  MyBuderus) beim Koppeln. Das Koppeln in der aktuellen App fragt nach einem
  neuen, wenn keines gespeichert ist, setzt es aber nicht immer auf dem
  Gateway; der sicherere Weg ist deshalb die alte Geräte-App. Die Integration
  setzt dieses Passwort nie selbst.
- Für die Cloud: die SingleKey ID der App, mit der das Gateway verbunden ist.
  Ohne Cloud-Konto stattdessen die Gateway-ID vom Aufkleber.
- Optional die Adresse des Gateways; bleibt sie leer, sucht die Integration das
  Heimnetz ab. Eine feste Adresse (Reservierung im Router) wird empfohlen.

## Einrichten

1. Füge die Integration mit **Cloud und lokaler Zugang** hinzu, wähle die Marke
   deiner App und melde dich an; die Einrichtung macht danach von selbst mit
   dem lokalen Zugang weiter. Bei einem bestehenden Eintrag öffne **Konfigurieren → Verbindungen → Lokalen Zugang einrichten (iCom-Gateway)**.
2. Ohne Cloud-Konto wähle stattdessen **Nur lokaler Zugang**, dann **iCom-Gateway**,
   und gib zusätzlich die Gateway-ID ein.
3. Gib die Adresse ein (oder lass sie leer), das Gateway-Passwort und das
   private Passwort.

Ohne Cloud-Konto liest die erste Erkennung das Gateway Pfad für Pfad und kann
einige Minuten dauern. Ein später mit **Cloud-Zugang verbinden** hinzugefügter
Cloud-Zugang führt dieselben Geräte und Entitäten weiter.

## Läuft mit

Von Nutzern gemeldet (Einzelheiten unter [bestätigte
Installationen](../confirmed-installations.de.md)):

- Buderus Logamax plus GB172, Gas-Brennwertkessel mit Logamatic RC310 und
  Logamatic web KM200: Werte über die Cloud und den lokalen Zugang.
- Bosch Compress 6000 AWM, Luft-Wasser-Wärmepumpe mit iCom-IP-Modul: Die
  Aufzeichnungen von Wärme und Strom stimmten bis auf die Rundung mit der App
  überein.
- Junkers Supraeco T (STM 120-2), Sole-Wasser-Wärmepumpe mit HPC400 und
  iCom-Gateway: grundlegende Werte über die Cloud und der lokale Zugang.
- Logamatic web KM200: Urlaube über die Cloud anlegen, ändern und löschen.

## Häufige Fragen

### Die Einrichtung meldet, die Antwort ließ sich nicht entschlüsseln. Was nun?

Meist weicht das private Passwort von dem ab, das das Gateway hat. Lege es neu
fest, am besten in der alten Geräte-App, und gib hier dasselbe ein. Meldet der
Dialog, dass kein privates Passwort gespeichert ist, lege auf demselben Weg
eines fest.

### Belastet der lokale Zugang das Gateway?

Er sendet immer nur eine Anfrage mit mindestens einer Sekunde Abstand, liest
Livewerte frühestens alle zwei Minuten und pausiert nach Fehlern. Antwortet das
Gateway gar nicht mehr, schalte den Zugang unter **Verbindungen** aus,
unterbrich kurz die Stromversorgung des Gateways und schalte den Zugang wieder
ein.

### Was fehlt ohne Cloud-Konto?

Aufzeichnungen, die Liste der Firmware-Updates und die optimierten Tarifstunden
einer Wärmepumpe. Urlaubszeiten, Zeitprogramme und die Gateway-Uhr werden nicht
geschrieben; der Urlaubskalender zeigt die Urlaube des Gateways, bietet aber
keine Änderung an.

### Kann ich die Open Web API nutzen?

Nein. Die Open Web API bedient nur K30/K30RF- und K40/K40RF-Gateways und lehnt
iCom-Gateways ab. Eine iCom-Anlage nutzt das App-Konto (SingleKey ID), den
lokalen Zugang oder beides. In der Einrichtung führt die Antwort **Mein Gerät
ist ein anderes (iCom, K21) oder ich weiß es nicht** zu diesen Wegen
([Welcher Zugang passt zu mir?](../access-guide.de.md)).

### Sehe ich, wann Bosch-Smart-Home-Thermostate Wärme anfordern?

Ja, über den vorübergehenden Raum-Sollwert von Heizkreis 1, den Komfortwärme
und Energiesparfunktion von Bosch Smart Home ändern. Siehe
[Bosch-Smart-Home-Thermostate](../bosch-smart-home.de.md).

## Mehr dazu

- [Lokaler Zugang für iCom-Gateways](../icom-local-access.de.md), mit
  [Schreiben](../icom-local-access.de.md#schreiben), [Ohne
  Cloud-Konto](../icom-local-access.de.md#ohne-cloud-konto) und [Datenschutz
  und Sicherheit](../icom-local-access.de.md#datenschutz-und-sicherheit)
- [Cloud-Zugang, lokaler Zugang und Betrieb ohne
  Cloud](../operation-without-cloud.de.md)
- [Integration hinzufügen](../setup.de.md#integration-hinzufügen) und [Welcher
  Zugang passt zu mir?](../access-guide.de.md)
- [Unterstützte Systeme](../compatibility.de.md)
