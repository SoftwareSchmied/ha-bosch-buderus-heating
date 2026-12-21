# Additional cloud devices: connection foundation

I added a separate Bacon connection for devices listed by the account's
claiming service. It supplies device selection, MQTT status and a diagnostic
connection entity. The integration supports these device families of this
cloud: [Midea/RWH water heaters](bacon-water-heaters.md),
[Midea Climate Series air conditioners](bacon-air-conditioners.md),
[seven Air purifier families](bacon-air-purifiers.md),
[three Dry dehumidifier families](bacon-dehumidifiers.md) and
[water softeners](bacon-water-softeners.md). Each
page names what is not yet tested on a real device.

## Setup and separation

Discovery uses the existing SingleKey ID authorization only when its granted
scope includes Bacon. During operation, both connections share the same token
manager, including serialized refresh and token persistence.

Setup offers gateways and additional devices separately. A Bacon-only account
can be configured. Only returned, explicitly selected identifiers are used.
Devices are added to the account in the app; the integration only reads the
account's device list and never pairs a device. Sharing a device with
another account, and accepting a device shared by someone else, stays in the
app as well: it creates an access key for another account, which Home
Assistant does not need. Entity identities combine a
separate namespace with a hash of account subject and device identifier. PointT
identities and settings remain unchanged. Each device shows the appliance type
it reports as its model in the device list of Home Assistant (never the title
given in the app), so several units can be told apart. Devices added to the
account later are selected under **Configure → Connections →** the cloud access
**→ Search and select devices**.

Each selected device receives **Device connection**. An offline status
received on the current connection shows disconnected, also when it is the
retained status redelivered after a restart, and it does not expire. Missing
current observations or removed membership make this entity unavailable, and
so does a connection loss once the short hold has ended (see below).

## Transport contract

| Operation | Contract |
| --- | --- |
| Account devices | HTTPS GET https://claiming.bacon.bosch-tt-cw.com/v2/users/self/devices (no region in the address), returning one record per device; only its serial number and region are read |
| Account devices, fallback | HTTPS GET https://claiming.euc1.bacon.bosch-tt-cw.com/v1/users/self/devices, returning a list of identifiers; used when the list above answers 404 or 405 or cannot be read, and the list above is asked again after an hour (details below) |
| Authentication | Bearer access token for HTTPS and the WebSocket upgrade |
| Broker | broker.euc1.bacon.bosch-tt-cw.com:443 (EU) or broker.use1.bacon.bosch-tt-cw.com:443 (US), by the account's region; TLS certificate validation, WebSocket /mqtt, MQTT 5 |
| MQTT credentials | Token subject as username, access token as password |
| Client identifier | 64 hexadecimal characters from SHA-256 over a random UUID's bytes |
| Subscription | users/{subject}/#, QoS 1; a reason code of 0x80 or higher is a failure |
| Device information | users/{subject}/devices/{device}/topics/info |
| Opaque metadata and sensor messages | Same device prefix with topics/meta and topics/sensor |
| Read state | Empty payload to shadows/state/get; response on shadows/state/get/accepted |
| Request change | {"state":{"desired":{...}}} to shadows/state/update |
| Confirmation | Newer accepted shadow containing the requested values in state.reported |
| Rejection | State get/update rejected topics, or MQTT/HTTP failure |

The client identifier format was checked with the real service. An arbitrary
text identifier was rejected with reason 135. The documented format connected
with the same account. No embedded application secrets are needed.

Token rotation renews the connection at once, without a pause and with the
device list of the last five minutes; diagnostics count these planned renewals
separately from reconnects. If renewals follow each other within five minutes,
the normal backoff applies. Each connection uses a fresh MQTT client without an
outgoing command queue from an earlier session. A refused MQTT sign-in (reason
134 or 135) is retried once with a refreshed token, as an HTTP 401 of the
device list is. Only a second refusal or another authentication error requests
renewed sign-in. A refused subscription counts as the connection failure
`subscription_rejected`. Connection failures back off (5 seconds, doubling up
to 300), and so do unexpected errors, which are logged once by their type.
A connection that worked for at least a minute starts the
backoff from the beginning: a short drop after a longer outage does not wait
the 300 seconds the outage reached, so the short hold below keeps the devices.
A connection dropped sooner keeps the growing wait. Quota errors wait at least 60
seconds; a longer Retry-After in seconds or as an HTTP date is honored up to
24 hours and pauses every request of this cloud of the access. This
pause is its own: a rate limit here never pauses the heating
cloud (PointT) of the same access, and a rate limit of the heating cloud never
pauses this one. The shared sign-in service has a pause of its own as well: a
limit of either cloud never holds back the token renewal, and a limit of the
sign-in service holds back only the renewal, so this cloud goes on with the
current token while it is valid and then waits (`paused`) without starting its
own pause (see [cloud pauses](cloud-pauses.md)). A
request blocked locally by the pause reports `paused` and waits for the end
of the pause without extending it. Configuration retry dialogs enforce their wait too.

Membership and state resynchronize every five minutes. A failed periodic
device list keeps the connection and the last confirmed membership; only an
authentication failure or a changed account still ends it. During a pause of
this cloud the state reads of that round are skipped. A newly enabled device whose
device list request fails is retried after at least one minute without
reconnecting its peers. Token checks and availability updates run every minute.
These are integration policies, not vendor limit claims. Bounds are 128 devices, 128 KiB per message, 16 JSON nesting
levels and an incoming queue of 256 messages. The answers of the device list,
the energy history and the energy totals are read up to 128 KiB and 64 JSON
nesting levels; a deeper or cut-off answer is an invalid answer. A number too
large for a float counts like a non-finite one: a message with it is refused,
a history or total value with it is left out.

## State and write rules for family adapters

The connection foundation stores metadata and sensor objects without assigning
units or controls; the family adapters, such as those for the
[water heaters](bacon-water-heaters.md) and the
[Midea Climate Series](bacon-air-conditioners.md), interpret them. The family
adapter must establish their meanings and validate requested fields against
current metadata.

The information timestamp is used only for ordering. Its epoch unit is not
established. The newest information message sets the online or offline status;
an explicit offline message takes effect immediately. An offline status cannot
come with a sign of life of the device, so it stays shown once received on the
current connection, also from a retained message. Information without a device
type keeps the known model. A changed type clears state, measurements and
metadata of the previous model and requests the device's metadata and state
again without reconnecting. Devices send information only on change and some
stay silent for hours, so the online status of the newest information message is
enough for availability. The stored message redelivered on a new connection
counts. There is no limit on its age. The state read every five minutes and the
per-field limits (measurements one hour, reported state 15 minutes) decide how
current values are. Messages from the device itself are still recorded as the
last sign of life, but only for diagnostics: information, a new sensor sample or
a state update with newly reported fields. Retained messages, duplicate
timestamps, metadata, desired-only acknowledgements and the responses to the
integration's own state reads never count as a sign of life. A membership loss
or an offline message still makes the device unavailable; a lost connection only
after the short hold described below. A re-added device starts without earlier
readings. A re-added device, or one that returns to the account, takes its
online status from the redelivered information even if its timestamp is
unchanged.

The hourly token renewal reconnects at once. The devices stay available and
entities write no unavailable state, with the readings of the previous
connection, under the same rules as every other cloud family (see
[a short cloud blip](reading-validity.md#a-short-cloud-blip)): the renewal begins
the outage without counting a failure, and every failed connection after it counts
one. The devices stay shown while at most three connections in a row failed and
the outage began less than five minutes ago; the information redelivered on the
new connection ends the outage earlier. A lost connection or a server error,
request limit or pause is counted the same way. Writing is blocked while a device
is only carried over. A fourth failed connection, the five minutes, or no
information from the new connection by then makes the devices unavailable. A
rejected sign-in, a changed account, a stopped source, a rejected subscription,
a membership loss, an offline message or an unexpected error makes them
unavailable at once. Expected, not yet observed on a real installation beyond
the planned renewal.

While the connection stands and a device is selected, I report the account as an
active client with a `POST` (JSON content type, body `{}`) to
`https://claiming.bacon.bosch-tt-cw.com/v1/users/self/live` (no region in the
address), right after subscribing and then every 300 seconds, as an open client
does. It uses the same token, the shared request slot and the pause of this
cloud. A 429 starts that pause without ending the connection. A 404 or 405 of
that address is followed once by the same report to the claiming service of the
account's region
(`https://claiming.euc1.bacon.bosch-tt-cw.com/v1/users/self/live` for the EU,
`use1` for the US); when that address takes it, the report stays there for the
session, and the diagnostics show `host: regional` instead of `regionless`
(never the address). A 404 or 405 of both stops the report for the rest of that
connection. A 401 renews the token once, as for every other request of this
cloud; a 403 or a second 401 stops it for the rest of the session; each is
logged once; a 415 (unsupported media type) is logged once as a warning and the
report is tried again; other failures never end the connection. This report is
expected to make the devices send measurements more often. It is untested on a
real unit; the effect has to be confirmed with a real device.

Sensor envelopes contain an optional deviceType and an items array. Each
item has its own integer timestamp. The newest unambiguous item extends
non-null fields in the current sample. Empty, retained and old messages do
not refresh readings. Each field retains its own observation time and
expires one hour after it was last reported. Reported state fields expire
after 15 minutes; the periodic state read every five minutes keeps them
current. After a restart, the first sample is dropped when its own time (seconds
since 1970) lies more than an hour back, so an old sample is never shown as a
current measurement.

The cloud service has an EU region (`euc1`) and a US region (`use1`). This
applies to every device kind of this cloud: air conditioners, water heaters, air
purifiers, dehumidifiers and water softeners. The device list names the region
of each device; the region most of the selected devices name is used for the
broker and the history service (when no selected device names a usable region,
all devices vote) (`https://history.<euc1|use1>.bacon.bosch-tt-cw.com/graphql`),
like the HomeCom Easy app does. A list without a usable region means the EU. If
a later device list names another region, the connection is set up again once
with the new broker, like a token renewal, without a sign-in error. If the new
list is not offered (404 or 405) or cannot be read before it has answered once
in the session, the earlier EU list is used and the new list is asked again
after an hour. Once the new list has answered, such an answer counts as a failed
request like a server error: the region and the last device list stay. If it
still answers so an hour after the first such answer, without a valid answer in
between, the new list counts as no longer offered: the earlier EU list is used
again, and the new list is asked again after an hour. A server error, a request
limit or a rejected sign-in is never a reason for the fallback. If the new list
names none of the selected devices, the earlier list is asked until it has
answered once in the session; a check without an answer (a server error, no
connection, a request limit) is made again an hour later at the earliest. If the
earlier list names one of the selected devices, it is used for the rest of the
session (region EU). Diagnostics show the region (`eu` or `us`), which list gave
it (`v2` or `v1_fallback`) and how often the region changed, never device data
from the list. On 25 November 2026 I read the new list once with my own account:
HTTP 200 with a JSON list, empty because the account has no such device. The
records and the choice of the region are tested with synthetic data only. US
accounts are expected to work but are not yet confirmed on a real system.

Shadows require integer version and timestamp fields and an object state.
A full get response replaces the reported snapshot; update responses merge
non-null reported fields. Desired-only acknowledgements preserve reported
values and do not refresh them or confirm writes. Each changed requested
field needs a newer reported observation. Duplicate updates cannot extend
its freshness. A full get can refresh unchanged fields and resolve uncertainty.
Conflicting observations of the same field at the same version are rejected.
Old and retained responses cannot confirm commands. New connections cannot
combine partial reports with cached fields from the previous connection.

Each internal write acquires a device lock, reads state and checks current
connectivity. A pending desired change of a field the command touches makes it
wait (`busy`); a pending change of another field does not block it. Numbers
compare by value, so 22 and 22.0 are equal; a boolean never equals a number. A
mandatory family validator checks permitted options and limits. An already
reported requested value causes no further command.

A PUBACK or accepted desired value is insufficient. A newer reported state
must match the request on the same connection. Rejection, removal, offline
status, cancellation or timeout leaves the outcome unconfirmed. No blind
retransmission follows. Each field of an unconfirmed command
that the reported state does not show is taken back once with `null` in
`state.desired` (never after a rejection or without the connection; counted
as `withdrawn_commands`). A field the unit did not take, for example Turbo while
Eco is on, then no longer blocks later commands of that field and is not carried
out much later. Expected, untested on a real unit. Before an unload (also the
one of a reload) or a stop of Home Assistant ends the connection, the open
fields of a running command are taken back once with `null` while the
connection still sends (best effort, at most about two seconds
altogether, never holding up the stop). When that does not get through, or a
lost connection stops a command, its open fields are kept per account and
device (not over a restart of Home Assistant), and the next command of such a
field replaces the own open request instead of waiting as `busy`. When
the unit already shows the new value, the own open request is taken back once
with `null`. The next command to a device also takes back the device's other
own open requests kept this way, for example Turbo. An open request that
another source changed since is never taken back and still makes a command of
that field wait. Except after a cancellation, a plain state read follows
at once while the connection still holds the device; its full response clears
the uncertainty, as any regular read does. Family adapters
must check state generation and the uncertainty flag before displaying
confirmed values.

No server compare-and-swap or client transaction token has been established.
The check confirms convergence to the requested state, not exclusive ownership
of the change. An external controller can still intervene. No generic Home
Assistant write service is exposed.

## Information fields

The information message (`topics/info`) is read field by field: a field
missing from a message keeps its known value, and a field that is not of the
expected kind is ignored, never the whole message. The timestamp is used for
ordering only when it is a whole number; the online status only when it is a
boolean.

| Entity or attribute | Field | Shown as |
| --- | --- | --- |
| Firmware version of the device in the device list | `appliance.firmwareVersion` | As sent; updated in the device registry when it changes, never cleared |
| Hardware version in the device list | `gateway.hardwareVersion` | As sent |
| Module firmware (diagnostic sensor, disabled) | `gateway.firmwareVersion` | As sent |
| Signal strength, Signal quality (diagnostic sensors, disabled) | `network.signalStrength`, `network.signalQuality` | As sent, without a unit |
| Fault (binary sensor, problem, enabled) | `errorInfo` (or `error`) | On for a reported fault, off for null or no field; attributes display code, cause code and severity |

The fault sensor exists for water heaters, air purifiers, air conditioners
and water softeners; the dehumidifiers show the same codes on their error
sensor. The severity follows the fault class: 1 to 6 locking, 7 to 12
blocking, 13 to 16 warning, 17 to 20 maintenance, any other class general. A
retained message without a fault never clears a fault already known; only a
live message does. A changed device type also clears the version and signal
fields. No fault text is shown or stored.

## Diagnostics and validation

The diagnostics contain aggregate connection, availability, received-state and
metadata counts (including `live_report`, `availability` and the `cloud_hold`
shared by every cloud family, see [diagnostics](diagnostics.md)), error
categories and unconfirmed-command counts. Planned token renewals are counted as
`renewals`, apart from `reconnects`. They export no token, subject, identifier,
model, sensor contents, network information or device name. Diagnostics cause no
cloud requests.

On 24 October 2026 I checked the actual account device-list request
(HTTP 200, empty list), MQTT authentication, subscription and clean disconnect.
I published no MQTT messages. The account has no Bacon device, so real-device
messages and physical writes remain untested.

Automated tests exercise real HTTP requests, the real aiomqtt MQTT 5 codec
against a local WebSocket broker, mixed and Bacon-only setup, token sharing,
identity preservation, redaction, ordering, timeouts and write confirmation.
All device examples in those tests are synthetic.

## Managed connection preparation

The prepared version 4 owner now uses the same MQTT and model contracts through
separate device bindings. One `CloudConnection` owns shared authentication and
account limits; `BaconPool` owns MQTT while any device binding is enabled.
`BaconDeviceAccess` gives each consumer access to its exact current device.
The existing entities accept the `BaconAccess` protocol for both this view and
legacy version 3 accounts.

Disabling one device retires its view, blocks further sends and cancels its
waiting reads and writes. Peer devices keep the connection. Reenabling replaces
the view and requests fresh metadata through a device subscription, even when
disable and enable overlap. Known version and timestamp boundaries reject older
messages. They do not establish causality for unversioned messages arriving on
the shared connection. The existing reported-state confirmation remains the
write contract.

Closing the last device stops MQTT without stopping PointT. Service failures
retry MQTT independently; authentication failures request sign-in for their
shared cloud connection. Before a new login replaces the current one, all
assigned gateways and devices must be verified, including disabled bindings.

Automated tests use actual HTTP and MQTT 5 WebSocket transport against local
servers for the existing warm-water, air-conditioner, purifier and dehumidifier
families. They cover confirmed commands, cancellation, overlapping selection,
membership loss, reconnection, token rotation, replacement login and shutdown.
Native HA platform tests additionally replace the guarded device view and verify
stable entity IDs, independent peers and confirmed commands through HA services
for five synthetic family examples. They do not establish compatibility with
untested appliances. Managed diagnostics now include each connection's
additional-cloud diagnostics separately, without exporting account or device
identities. Normal setup now uses entry version 4 after validated migration.
Local product access remains separate and disabled.

## Deutsch

Ich habe eine getrennte Bacon-Verbindung für weitere Cloud-Geräte ergänzt.
Sie bietet Geräteauswahl, Verbindung und **Geräteverbindung** als
Diagnoseentität. Die Integration unterstützt diese Gerätefamilien dieser Cloud:
[Midea/RWH-Warmwassergeräte](bacon-water-heaters.md),
[Klimageräte der Midea Climate Series](bacon-air-conditioners.md),
[sieben Luftreiniger-Familien](bacon-air-purifiers.md),
[drei Dry-Luftentfeuchter-Familien](bacon-dehumidifiers.md) und
[Wasserenthärter](bacon-water-softeners.md). Jede
Seite nennt, was an einem echten Gerät noch nicht getestet ist.

Ich verwende die vorhandene SingleKey-ID-Anmeldung mit passender Berechtigung
und dieselbe gesicherte Token-Erneuerung. Gateways und weitere Geräte bleiben
getrennt. Auch ein Konto ausschließlich mit weiteren Geräten ist möglich. Nur
gemeldete und ausdrücklich ausgewählte Kennungen werden übernommen. Geräte
werden in der App zum Konto hinzugefügt; die Integration liest nur die
Geräteliste des Kontos und koppelt nie ein Gerät. Ein Gerät mit einem anderen
Konto teilen und ein von jemand anderem geteiltes Gerät annehmen bleibt
ebenfalls in der App: Das erzeugt einen Zugangsschlüssel für ein fremdes
Konto, den Home Assistant nicht braucht. Bestehende PointT-Entitäten
behalten ihre Identität. Jedes Gerät zeigt den gemeldeten Gerätetyp als Modell
in der Geräteliste von Home Assistant (nie den in der App vergebenen Namen),
damit sich mehrere Geräte unterscheiden lassen. Später zum Konto hinzugefügte
Geräte werden unter **Konfigurieren → Verbindungen →** Cloud-Zugang **→ Geräte
suchen und auswählen** ausgewählt.

Die Verbindung nutzt MQTT 5 über einen TLS-gesicherten WebSocket. Die
Verbindungskennung besteht aus 64 hexadezimalen Zeichen, gebildet aus
SHA-256 über zufällige UUID-Bytes. Nach einem Abbruch wird ein neuer Client
angelegt. Alte ausgehende Befehle werden nicht übernommen. Bei Anmeldefehlern
wird eine neue Anmeldung angefordert. Anfragelimits und Wartezeiten gelten
auch bei Fehlern. Geräteliste und Zustand werden alle fünf Minuten abgeglichen.
Scheitert dieser Abgleich der Geräteliste vorübergehend, bleibt die Verbindung
mit den zuletzt bestätigten Geräten bestehen; nur ein Anmeldefehler oder ein
anderes Konto beendet sie. Lehnt der Broker die Anmeldung ab (Code 134 oder
135), versuche ich es zuerst einmal mit einem frisch erneuerten Token. Ein
abgelehntes Abonnement gilt als Verbindungsfehler und wird mit wachsender
Wartezeit wiederholt (5 Sekunden, verdoppelt bis 300), ebenso ein unerwarteter
Fehler, dessen Typ einmal im Protokoll erscheint. Nach einer Verbindung, die
mindestens eine Minute stand, beginnt diese Wartezeit wieder von vorn: Ein
kurzer Abbruch nach einem längeren Ausfall wartet nicht die
300 Sekunden des Ausfalls, die kurze Haltezeit behält die Geräte also. Eine
früher abgebrochene Verbindung behält die wachsende Wartezeit. Ein Anfragelimit pausiert alle Anfragen dieser Cloud des Zugangs;
das ist eine eigene Pause: Ein Limit hier pausiert nie die
Heizungs-Cloud (PointT) desselben Zugangs und ein Limit der Heizungs-Cloud nie
diese. Auch der gemeinsame Anmeldedienst hat eine eigene Pause: Ein Limit
einer der beiden Clouds hält die Token-Erneuerung nie an, und ein Limit des
Anmeldedienstes hält nur die Erneuerung an; diese Cloud arbeitet mit dem
aktuellen Token weiter, solange es gilt, und wartet danach (`paused`), ohne
eine eigene Pause zu starten.
Eine lokale Sperre während dieser Pause verlängert sie nicht. Die stündliche Token-Erneuerung verbindet
sofort neu, ohne Pause und mit der Geräteliste der letzten fünf Minuten.
Die Grenzen von 128 Geräten, 128 KiB pro Nachricht, 16 JSON-Ebenen und
256 eingehenden Nachrichten sind eigene Schutzgrenzen. Die Antworten der
Geräteliste, des Energieverlaufs und der Energiesummen lese ich bis 128 KiB
und 64 JSON-Ebenen; eine tiefere oder abgeschnittene Antwort ist ungültig.
Eine Zahl, die für eine Gleitkommazahl zu groß ist, zählt wie eine nicht
endliche: Eine Meldung damit wird verworfen, ein Verlaufs- oder Summenwert
damit bleibt weg.

Den Online- oder Offline-Status liefert die neueste Informationsmeldung.
Eine ausdrückliche Offline-Meldung wirkt sofort. Eine auf der aktuellen
Verbindung empfangene Offline-Meldung zeigt das Gerät als getrennt, auch nach
einem Neustart und ohne Ablauf nach einer Stunde. Eine Informationsmeldung ohne
Gerätetyp lässt das bekannte Modell unverändert; nach einem echten
Modellwechsel fordere ich Metadaten und Zustand ohne Neuverbindung erneut an.
Geräte senden Informationen nur bei Änderungen, manche stundenlang nichts. Für
die Verfügbarkeit genügt deshalb der Online-Status der neuesten
Informationsmeldung; die beim Wiederverbinden erneut
zugestellte gespeicherte Meldung zählt, ohne Altersgrenze. Wie aktuell Werte sind,
bestimmen die Zustandsabfrage alle fünf Minuten und die Fristen je Wert (Messwerte
eine Stunde, gemeldeter Zustand 15 Minuten). Meldungen des Geräts selbst
speichere ich weiter als letztes Lebenszeichen, aber nur für die Diagnose. Antworten
auf meine eigenen Zustandsabfragen, gespeicherte Meldungen und Metadaten zählen
dabei nicht. Geräteentfernung oder eine
Offline-Meldung machen das Gerät weiterhin nicht verfügbar, ein
Verbindungsverlust erst nach der unten beschriebenen kurzen Haltezeit. Nach einer
Geräteentfernung oder einem erneut hinzugefügten Gerät beginnt die Anzeige ohne
frühere Werte. Die Einheit des Informationszeitstempels ist noch nicht belegt;
ich verwende ihn nur für die Reihenfolge.

Die stündliche Token-Erneuerung verbindet sofort neu. Die Geräte bleiben mit den
Werten der vorherigen Verbindung verfügbar und die Entitäten schreiben keinen
Zustand „nicht verfügbar“, nach denselben Regeln wie jede andere Cloud-Familie
(siehe [kurze Cloud-Störung](reading-validity.md#a-short-cloud-blip)): Die
Erneuerung beginnt den Ausfall, ohne einen Fehlschlag zu zählen, jede danach
fehlgeschlagene Verbindung zählt einen. Die Geräte bleiben angezeigt, solange
höchstens drei Verbindungen in Folge scheiterten und der Ausfall weniger als
fünf Minuten zurückliegt; die erneut zugestellte Informationsmeldung beendet den
Ausfall früher. Ein Verbindungsverlust oder ein Serverfehler, Anfragelimit oder
eine Pause zählt genauso. Schreiben ist gesperrt, solange ein Gerät nur
übernommen ist. Eine vierte fehlgeschlagene Verbindung, die fünf Minuten oder
fehlende Information der neuen Verbindung bis dahin machen die Geräte nicht
verfügbar. Abgelehnte Anmeldung, geändertes Konto, gestoppte Quelle, abgelehntes
Abonnement, Geräteentfernung, Offline-Meldung oder ein unerwarteter Fehler machen
sie sofort nicht verfügbar. Erwartet, an einer echten Anlage außer der geplanten
Erneuerung noch nicht beobachtet.

Solange die Verbindung steht und ein Gerät ausgewählt ist, melde ich das Konto
als aktiven Client mit einem `POST` (JSON-Inhaltstyp, Körper `{}`) an
`https://claiming.bacon.bosch-tt-cw.com/v1/users/self/live`, direkt nach dem
Abonnement und dann alle 300 Sekunden, wie ein geöffneter Client. Dabei
gelten dasselbe Token, der gemeinsame Anfrageplatz und die Pause dieser Cloud.
Auf ein 404 oder 405 dieser Adresse folgt einmal dieselbe
Meldung an den Dienst der Region des Kontos (`claiming.euc1…` bzw.
`claiming.use1…`); nimmt diese Adresse sie an, bleibt die Meldung für die
Sitzung dort, und die Diagnose zeigt `host: regional` statt `regionless`.
Erst wenn beide mit 404 oder 405 antworten, endet die Meldung für die Verbindung.
Ein 401 erneuert das Token einmal, wie bei jeder anderen
Anfrage dieser Cloud. Ein
429 startet diese Pause ohne die Verbindung zu beenden; ein 403 oder ein
zweites 401 stoppt die Meldung für den Rest der Sitzung (einmal im Protokoll
vermerkt); andere Fehler
beenden die Verbindung nie; ein 415 (nicht unterstützter Medientyp) wird einmal als
Warnung vermerkt und die Meldung später erneut versucht. Erwartet wird, dass die Geräte dadurch Messwerte
häufiger senden. Das ist auf einem echten Gerät ungetestet und muss dort
bestätigt werden.

Nach einem Neustart verwerfe ich die erste Messprobe, wenn ihre eigene Zeit
(Sekunden seit 1970) mehr als eine Stunde zurückliegt; eine alte Probe erscheint
so nie als aktuelle Messung.

Der Cloud-Dienst hat eine EU-Region (`euc1`) und eine US-Region (`use1`). Das
gilt für alle Gerätearten dieser Cloud: Klimageräte, Warmwassergeräte,
Luftreiniger, Luftentfeuchter und Wasserenthärter. Die Geräteliste kommt von
`https://claiming.bacon.bosch-tt-cw.com/v2/users/self/devices` (ohne Region in der
Adresse) und nennt je Gerät die Region; die Region der meisten ausgewählten Geräte
(nennt keines eine verwertbare Region, zählen alle Geräte)
bestimmt Broker (`broker.<euc1|use1>.bacon.bosch-tt-cw.com:443`) und Verlaufsdienst
(`https://history.<euc1|use1>.bacon.bosch-tt-cw.com/graphql`), wie in der App
HomeCom Easy. Ohne verwertbare Region gilt die EU. Nennt eine spätere Geräteliste
eine andere Region, baue ich die Verbindung einmal mit dem neuen Broker neu auf,
wie bei einer Token-Erneuerung und ohne Anmeldefehler. Antwortet die neue Liste
mit 404 oder 405 oder ist sie nicht lesbar, bevor sie in der Sitzung einmal
geantwortet hat, verwende ich die bisherige EU-Liste (`/v1` auf
`claiming.euc1…`) und frage die neue Liste nach einer Stunde erneut. Hat die neue
Liste einmal geantwortet, gilt eine solche Antwort als fehlgeschlagene Anfrage
wie ein Serverfehler: Region und letzte Geräteliste bleiben. Antwortet sie
eine Stunde nach der ersten solchen Antwort, ohne gültige Antwort dazwischen,
noch immer so, gilt sie als nicht mehr angeboten: Dann verwende ich wieder die
bisherige EU-Liste und frage die neue nach einer Stunde erneut. Serverfehler,
Anfragelimit oder abgelehnte Anmeldung lösen den Rückfall nie aus. Nennt die
neue Liste keines der ausgewählten Geräte, frage ich die bisherige Liste, bis
sie in der Sitzung einmal geantwortet hat; eine Prüfung ohne Antwort
(Serverfehler, keine Verbindung, Anfragelimit) wiederhole ich frühestens eine
Stunde später. Nennt die bisherige Liste eines der Geräte, gilt sie für den Rest
der Sitzung (Region EU). Die aktive
Client-Meldung geht an `https://claiming.bacon.bosch-tt-cw.com/v1/users/self/live`.
Die Diagnose zeigt Region (`eu` oder `us`), die Quelle der Liste (`v2` oder
`v1_fallback`) und die Zahl der Regionswechsel, nie Gerätedaten aus der Liste.
Am 25.11.2026 habe ich die neue Liste einmal mit meinem eigenen Konto gelesen:
HTTP 200 mit einer JSON-Liste, leer, weil das Konto kein solches Gerät hat.
Einträge und Regionswahl sind nur mit synthetischen Daten getestet; US-Konten
sollten funktionieren, sind aber an keiner echten Anlage bestätigt.

Die interne Schreibgrundlage prüft Zustand, offene Änderungen und eine
verpflichtende Prüfung durch den jeweiligen Geräteadapter. Nur eine offene
Änderung eines Felds, das der Befehl selbst setzt, lässt ihn warten (`busy`);
eine offene Änderung eines anderen Felds sperrt nicht. Erst ein neuerer
gemeldeter Zustand mit den gewünschten Werten bestätigt das Ergebnis.
Eine reine Empfangsbestätigung genügt nicht. Bei unklarem Ausgang erfolgt
kein zweiter Befehl, sondern sofort eine reine Zustandsabfrage, deren Antwort
die Unsicherheit auflöst. Davor nehme ich jedes Feld eines
unbestätigten Befehls, das der gemeldete Zustand nicht zeigt, einmal mit `null`
in `state.desired` zurück (nie nach einer Ablehnung oder ohne Verbindung;
Diagnose `withdrawn_commands`). Ein Feld, das das Gerät nicht übernommen hat,
etwa Turbo bei aktivem Eco, sperrt so keine späteren Befehle dieses Felds mehr
und wird nicht viel später doch noch ausgeführt. Erwartet, an keinem echten
Gerät getestet. Bevor ein Entladen (auch beim Neuladen) oder ein Stopp von Home
Assistant die Verbindung beendet, nehme ich die offenen Felder eines laufenden
Befehls einmal mit `null` zurück, solange die Verbindung noch sendet
(nach bestem Bemühen, insgesamt höchstens etwa zwei Sekunden, der Stopp wartet
nie länger). Kommt das nicht durch oder stoppt eine verlorene Verbindung einen
Befehl, merke ich mir seine offenen Felder je Konto und Gerät (nicht über einen
Neustart von Home Assistant hinweg). Der nächste Befehl eines solchen Felds
ersetzt dann die eigene offene Anforderung, statt als `busy` zu warten.
Zeigt das Gerät den neuen Wert bereits, nehme ich die eigene offene Anforderung
einmal mit `null` zurück. Der nächste Befehl an ein Gerät nimmt auch die
übrigen so gemerkten eigenen offenen Anforderungen dieses Geräts zurück, etwa
Turbo. Eine offene Anforderung, die eine andere Bedienung inzwischen geändert
hat, nehme ich nie zurück; ein Befehl desselben Felds wartet dann weiterhin. Zahlen vergleiche ich dabei nach ihrem Wert, 22 und
22.0 sind also gleich. Ohne belegte serverseitige Konfliktsperre können
gleichzeitige Änderungen durch andere Bedienungen nicht vollständig
ausgeschlossen werden. Es gibt keinen allgemeinen Schreibdienst.
Die Adapter müssen Verbindungsstand und unbestätigte Ergebnisse beachten.

Die Diagnose enthält ausschließlich Zähler und Fehlerkategorien. Zugangsdaten,
Gerätekennungen, Namen, Netzwerkdaten und Anlagenwerte bleiben ausgeschlossen.
Die Diagnose erzeugt keine zusätzlichen Anfragen.

Am 24.10.2026 habe ich die Geräteliste mit HTTP 200 und anschließend Anmeldung,
Abonnement und Trennung am echten Broker geprüft. Die Geräteliste war leer.
Ich habe dabei keine MQTT-Nachricht veröffentlicht. Reale Gerätemeldungen und
Schreibtests stehen aus. Die automatisierten Geräteprüfungen verwenden
ausdrücklich synthetische Daten.

### Informationsfelder

Die Informationsmeldung (`topics/info`) wird Feld für Feld gelesen: Ein Feld,
das in einer Meldung fehlt, behält seinen bekannten Wert, und ein Feld nicht
der erwarteten Art wird übergangen, nie die ganze Meldung. Der Zeitstempel
dient nur als ganze Zahl der Reihenfolge, der Online-Status nur als
Wahrheitswert.

| Entität oder Attribut | Feld | Anzeige |
| --- | --- | --- |
| Firmware-Version des Geräts in der Geräteliste | `appliance.firmwareVersion` | Wie gesendet; im Geräteregister aktualisiert, wenn sie sich ändert, nie gelöscht |
| Hardware-Version in der Geräteliste | `gateway.hardwareVersion` | Wie gesendet |
| Modul-Firmware (Diagnosesensor, deaktiviert) | `gateway.firmwareVersion` | Wie gesendet |
| Signalstärke, Signalqualität (Diagnosesensoren, deaktiviert) | `network.signalStrength`, `network.signalQuality` | Wie gesendet, ohne Einheit |
| Störung (Binärsensor, Problem, aktiviert) | `errorInfo` (oder `error`) | An bei gemeldeter Störung, aus bei null oder ohne Feld; Attribute Anzeigecode, Ursachencode und Schweregrad |

Den Störungssensor gibt es für Warmwassergeräte, Luftreiniger, Klimageräte und
Wasserenthärter; die Luftentfeuchter zeigen dieselben Codes an ihrem
Fehlersensor. Der Schweregrad folgt der Störungsklasse: 1 bis 6 verriegelnd,
7 bis 12 blockierend, 13 bis 16 Warnung, 17 bis 20 Wartung, jede andere Klasse
allgemein. Eine gespeicherte (retained) Meldung ohne Störung löscht nie eine
bereits bekannte Störung; das kann nur eine Live-Meldung. Ein geänderter
Gerätetyp löscht auch die Versions- und Signalfelder. Ein Störungstext wird
weder gezeigt noch gespeichert.
