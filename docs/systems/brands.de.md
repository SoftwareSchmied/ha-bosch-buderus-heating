# IVT, Junkers, Nefit, Worcester, Vulcano und e.l.m. leblanc in Home Assistant

**Kurz gesagt:** Anlagen, die in der App IVT Anywhere II eingerichtet sind, und
Anlagen von Junkers, Nefit, Worcester, Vulcano und e.l.m. leblanc in HomeCom
Easy nutzen dieselbe Cloud wie Bosch und Buderus und funktionieren genauso:
Wähle in der Einrichtung Bosch und melde dich mit der SingleKey ID dieser App
an. Die älteren Thermostate Nefit Easy, ELM Touch und Vulcano ControlConnect
sind anders; siehe unten.

## Welche App, welche Auswahl

| Deine App | Marken | In der Einrichtung wählen |
| --- | --- | --- |
| HomeCom Easy | Bosch, Junkers, Nefit, Worcester, Vulcano, e.l.m. leblanc | Bosch |
| IVT Anywhere II | IVT | Bosch |
| MyBuderus | Buderus | Buderus |

Entscheidend ist die App, nicht das Logo auf dem Gerät.

## Was du bekommst

Dasselbe wie bei einer Anlage von Bosch oder Buderus; es hängt vom Gateway ab:

- [MX400 und K40/K40RF](mx400-k40.de.md): alles über die Cloud, Werte auch
  lokal. Der lokale Zugang erkennt K40/K40RF-Gateways von Bosch, Buderus, IVT,
  Vulcano und Worcester.
- [MX300 und K30/K30RF](mx300-k30.de.md): über die Cloud.
- [iCom-Gateways](km200-icom.de.md), auch das IVT/Bosch-IP-Modul: Cloud und
  lokaler Zugang, Werte und Änderungen, auch ohne Cloud-Konto.

## Was du brauchst

- Die Anlage eingerichtet in HomeCom Easy oder IVT Anywhere II und die
  SingleKey ID dieser App.
- Für den lokalen Zugang eines iCom-Gateways: sein Gateway-Passwort und sein
  privates Passwort (siehe [KM200 und andere iCom-Gateways](km200-icom.de.md)).

## Einrichten

1. Installiere die Integration und füge sie mit **Cloud-Zugang** hinzu, oder
   mit **Cloud und lokaler Zugang**, wo dein Gateway das erlaubt.
2. Wähle Bosch als Marke.
3. Melde dich mit der SingleKey ID von HomeCom Easy oder IVT Anywhere II an und
   wähle die Gateways aus.

## Läuft mit

Eine Junkers Supraeco T (STM 120-2), Sole-Wasser-Wärmepumpe mit HPC400 und
iCom-Gateway: grundlegende Werte über die Cloud und der lokale Zugang
(0.9.3-beta.8), nachdem das private Passwort mit der App IVT Anywhere auf dem
Gateway festgelegt worden war. Wenn du eine Anlage einer dieser Marken
betreibst, teile sie bitte unter [Share your
installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81).

## Nefit Easy, ELM Touch und Vulcano ControlConnect

Diese Thermostate verbinden sich über eine eigene, ältere Verbindung (XMPP).
Die Integration meldet sich bei der Cloud der aktuellen Apps an und hat keine
XMPP-Verbindung, daher erreicht ihr Cloud-Zugang sie nicht. Der lokale Zugang
funktioniert mit iCom-Gateways, die eine lokale Weboberfläche haben (KM200,
KM100, KM50, IP inside, MB LAN 2/LANi und das IVT/Bosch-IP-Modul); diese
Thermostate gehören nicht dazu. Hat deine Anlage eines dieser Gateways, kannst
du es über seinen [lokalen Zugang](km200-icom.de.md) verbinden, auch ohne
Cloud-Konto.

## Häufige Fragen

### Warum Bosch wählen für eine IVT-Anlage?

IVT Anywhere II nutzt dieselbe Cloud wie HomeCom Easy, die App von Bosch. In
der Einrichtung zählt sie deshalb als Bosch-App, und du meldest dich mit der
SingleKey ID von IVT Anywhere II an.

### Meine Anlage ist in einer älteren App. Was nun?

Ist die App eine der älteren Geräte-Apps eines iCom-Gateways (zum Beispiel
MyDevice, EasyRemote oder IVT Anywhere), lässt sich das Gateway über seinen
lokalen Zugang verbinden; das private Passwort, das du in dieser App festgelegt
hast, ist das, das die Integration braucht.

## Mehr dazu

- [Unterstützte Systeme](../compatibility.de.md)
- [Mit SingleKey ID anmelden](../setup.de.md#sign-in-with-singlekey-id)
- [Lokaler Zugang für iCom-Gateways](../icom-local-access.de.md)
- [Bestätigte Installationen](../confirmed-installations.de.md)
