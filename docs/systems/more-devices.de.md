# Wallboxen, Klimageräte und weitere Geräte

**Kurz gesagt:** Neben der Heizung verbindet die Integration weitere Geräte
desselben Kontos: Wallboxen, Klimageräte, Luftentfeuchter, Luftreiniger,
Warmwasserbereiter und Wasserenthärter wie den Buderus Logawater Soft WE800i.
Sie laufen über die Cloud; mehrere ihrer Bedienelemente sind an einem echten
Gerät noch erwartet, ungetestet und deshalb standardmäßig deaktiviert.

## Was du bekommst

- [Wallboxen](../pointt-wallboxes.md): Ladezustand, Energie und Ladeverlauf;
  Start und Pause, Ladestrom, Boost und Ladestrategie; weitere Einstellungen,
  standardmäßig deaktiviert.
- Klimageräte: [Climate Series](../bacon-air-conditioners.md) und [Klimageräte
  an einem PointT-Gateway](../pointt-air-conditioners.md), mit Ein/Aus,
  Betriebsart, Zieltemperatur und Lüfter.
- [Luftentfeuchter](../bacon-dehumidifiers.md) (Dry 4000i/6000i/8000i) und
  [Luftreiniger](../bacon-air-purifiers.md) (sieben Familien).
- [Warmwasserbereiter](../bacon-water-heaters.md) mit Betriebsart und
  Zieltemperatur.
- Wasserenthärter: der [WE800i](../water-softener.md) und die [Wasserenthärter
  der weiteren Cloud](../bacon-water-softeners.md), mit Salzstand, Weichwasser,
  Durchfluss und Regeneration.

Die Tabelle unten nennt jede Gerätefamilie mit dem, was sie anzeigt und
bedient.

## Was du brauchst

- Das Gerät in seiner App deinem Konto hinzugefügt; die Integration koppelt nie
  ein Gerät.
- Die SingleKey ID dieses Kontos.

## Einrichten

1. Füge die Integration mit **Cloud-Zugang** hinzu und melde dich an.
2. Wähle die Gateways und Geräte aus, die Home Assistant nutzen soll;
   Warmwasserbereiter, Klimageräte, Luftreiniger und Luftentfeuchter stehen
   getrennt von den Gateways in der Liste.
3. Für ein Gerät, das später zum Konto kommt, öffne **Konfigurieren → Verbindungen**,
   wähle den Cloud-Zugang und dann **Geräte suchen und auswählen**.

## Läuft mit

Von Nutzern gemeldet (Einzelheiten unter [bestätigte
Installationen](../confirmed-installations.de.md)):

- Bosch Power Charge 7000i S, Wallbox (Software 5.3.0): der Ladeverlauf, und
  der Gesamtzähler der Energie stimmt mit der Wallbox-App überein.
- Bosch Dry 6000i, Luftentfeuchter: Bedienung als funktionierend gemeldet.
- Zwei Klimageräte von Bosch: Verfügbarkeit und Raumtemperatur, zwei Tage lang
  stabil.
- Buderus Logawater Soft WE800i: Salzstand, verfügbares Weichwasser,
  Durchfluss, Regenerationszustand, Zeit bis zur nächsten Regeneration und
  Salzmangel; Bedienung nicht getestet.

## Häufige Fragen

### Welche Bedienelemente der Wallbox sind deaktiviert?

Lastmanagement, Phasengrenzen, Sperre, Name, Preise und der Solar-Zuschuss
sind standardmäßig deaktiviert; die Bedienelemente zum Laden (Start, Pause,
Ladestrom, Boost, Ladestrategie) sind aktiviert. Alle sind an einer echten
Wallbox erwartet, ungetestet. Du kannst die übrigen auf der Geräteseite der
Wallbox aktivieren.

### Haben diese Geräte einen lokalen Zugang?

Nein. Der lokale Zugang umfasst nur die Heizungsanlage eines Gateways; alle
anderen Gerätefamilien sind über die Cloud angebunden.

## Alle Gerätefamilien im Überblick
