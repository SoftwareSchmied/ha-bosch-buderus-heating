<!-- site:en -->

# Cloud pauses after rate limits

When the Bosch cloud answers with HTTP 429, I stop the cloud requests of the
affected service of that saved cloud access until the requested time has
passed. For the heating cloud (PointT) this covers regular polling, device
checks and reconnection. Since 0.9.3-beta.8 each service of an access pauses on
its own: the heating cloud, the additional cloud devices (Bacon) and the shared
sign-in service (token renewal). A rate limit of one of them never pauses
another one of the same access:

- A rate limit of the heating cloud or of the additional cloud never holds back
  the token renewal; the other cloud renews its token and goes on.
- A rate limit of the sign-in service holds back only the token renewal. Both
  clouds go on with the current access token while it is valid. Only once it
  has ended do their requests wait for the end of the sign-in pause; this wait
  starts no pause of their own, counts as no rate limit of the heating cloud and
  raises no repair. The connection state then shows "paused until …".

Local access to the gateway is independent and keeps running.

## Requested duration

- `Retry-After` is read as seconds or as an HTTP date. The SingleKey ID token
  endpoint, PointT and additional cloud devices use the same interpretation.
- The requested time is honored in full, with a minimum of 60 seconds. A safety
  bound of 24 hours only protects against nonsensical values.
- Without a usable value, 300 seconds apply. A rate-limited item inside a
  batch response also uses 300 seconds.
- A new rate limit can extend a running pause but never shortens it.

## Restarts

The pause belongs to one saved cloud access, identified by the configuration
entry and its connection, and to one service (the pause of the additional cloud
is stored with the suffix `:bacon` on the connection, the pause of the sign-in
service with `:auth`, so an older version ignores them). It is stored in
`.storage/bosch_buderus_heating.cloud_pauses` and loaded before the first cloud
request after a Home Assistant restart.

Real time that passed while Home Assistant was stopped is deducted. A restored
pause is never longer than the saved remaining time; if the system clock moved
backwards, the saved remaining time applies. A forward clock jump during the
downtime cannot be told apart from real downtime.

A replacement sign-in for the same access keeps its pause. Removing an access
or the whole entry deletes its pause. A newly added access receives a new
connection ID and therefore never inherits a pause from an earlier one.

## Diagnostics

Each cloud connection reports `cloud_pause` (the heating cloud) and, since
0.9.3-beta.8, `bacon_pause` (the additional cloud) and `auth_pause` (the
sign-in service), each with `active`, `remaining_seconds`,
`restored_after_restart` and `persistence_available`. Diagnostics make no
cloud request and contain no account identifiers.

<!-- site:de -->

## Deutsch

Antwortet die Bosch-Cloud mit HTTP 429, halte ich die Cloud-Anfragen des
betroffenen Dienstes dieses gespeicherten Cloud-Zugangs an, bis die verlangte
Zeit vergangen ist. Bei der Heizungs-Cloud (PointT) betrifft das die
regelmäßige Abfrage, Geräteprüfungen und die Wiederverbindung. Seit
0.9.3-beta.8 pausiert jeder Dienst eines Zugangs für sich: die Heizungs-Cloud,
die weiteren Cloud-Geräte (Bacon) und der gemeinsame Anmeldedienst
(Token-Erneuerung). Ein Anfragelimit eines dieser Dienste pausiert nie einen
anderen desselben Zugangs:

- Ein Limit der Heizungs-Cloud oder der weiteren Cloud hält die
  Token-Erneuerung nie an; die andere Cloud erneuert ihr Token und läuft
  weiter.
- Ein Limit des Anmeldedienstes hält nur die Token-Erneuerung an. Beide Clouds
  arbeiten mit dem aktuellen Zugriffstoken weiter, solange es gilt. Erst wenn
  es abgelaufen ist, warten ihre Anfragen auf das Ende dieser Anmeldepause;
  dieses Warten startet keine eigene Pause, zählt nicht als Anfragelimit der
  Heizungs-Cloud und erzeugt keine Reparaturmeldung. Der Verbindungszustand
  zeigt dann „pausiert bis …“.

Der lokale Zugang zum Gateway ist davon unabhängig und läuft weiter.

### Verlangte Dauer

- `Retry-After` wird als Sekunden oder als HTTP-Datum gelesen. Der
  Token-Endpunkt der SingleKey ID, PointT und die weiteren Cloud-Geräte
  verwenden dieselbe Auslegung.
- Die verlangte Zeit wird vollständig eingehalten, mindestens aber 60 Sekunden.
  Eine Sicherheitsgrenze von 24 Stunden schützt nur vor unsinnigen Werten.
- Ohne verwertbaren Wert gelten 300 Sekunden. Auch ein einzelner Eintrag mit
  Anfragelimit in einer Sammelantwort verwendet 300 Sekunden.
- Ein neues Anfragelimit kann eine laufende Pause verlängern, verkürzt sie aber
  nie.

### Neustarts

Die Pause gehört zu einem gespeicherten Cloud-Zugang, erkennbar am
Konfigurationseintrag und seiner Verbindung, und zu einem Dienst (die Pause der
weiteren Cloud wird mit dem Zusatz `:bacon` an der Verbindung gespeichert, die
des Anmeldedienstes mit `:auth`, sodass eine ältere Version sie ignoriert). Sie
wird in `.storage/bosch_buderus_heating.cloud_pauses` gespeichert und nach
einem Neustart von Home Assistant vor der ersten Cloud-Anfrage geladen.

Echte Zeit, die vergangen ist, während Home Assistant gestoppt war, wird
abgezogen. Eine wiederhergestellte Pause ist nie länger als die gespeicherte
Restzeit; ging die Systemuhr zurück, gilt die gespeicherte Restzeit. Ein
Vorwärtssprung der Uhr während der Ausfallzeit lässt sich nicht von echter
Ausfallzeit unterscheiden.

Eine erneute Anmeldung für denselben Zugang behält dessen Pause. Das Entfernen
eines Zugangs oder des ganzen Eintrags löscht seine Pause. Ein neu
hinzugefügter Zugang erhält eine neue Verbindungs-ID und übernimmt daher nie
die Pause eines früheren.

### Diagnose

Jede Cloud-Verbindung meldet `cloud_pause` (die Heizungs-Cloud) und seit
0.9.3-beta.8 `bacon_pause` (die weitere Cloud) und `auth_pause` (den
Anmeldedienst), jeweils mit `active`, `remaining_seconds`,
`restored_after_restart` und `persistence_available`. Die Diagnose stellt keine
Cloud-Anfrage und enthält keine Kontokennungen.
