# Connection recovery and sign-in lifecycle

<!-- site:en -->

## English

The corrections below are included in stable **0.8.2** and were introduced
in **0.8.2-beta.7** through PR #86. They are not
included in the older 0.8.2-beta.6 or 0.8.1 packages.

I reviewed token rotation, temporary connection failures and reauthentication
following [issue #49](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/49).
That report contains an earlier rejected refresh token and a later outage that
also affected MyBuderus. The available evidence does not establish a common
cause or prove that the corrections below explain either incident.

### Changes

- Concurrent callers share one pending refresh, including its failure result.
  Cancelling a caller does not cancel the refresh itself. If the server has
  rotated the credential, the completed response is still saved. Following
  callers wait for that persistence step before receiving the token.
- Setup retries and explicit reloads reuse the existing token manager when the
  stored credentials still match, including reconfiguration of an unloaded
  entry. Authentication state survives Home Assistant removing `runtime_data`
  during unload. An unfinished refresh is not replaced by a second refresh
  using the same credential. Removing the entry clears its account memory.
- A rejected refresh token is not repeatedly submitted by other callers of
  that manager. A new interactive sign-in creates a new manager. A temporary
  connection or service failure remains eligible for a later refresh attempt.
- An OAuth request limit activates the pause of the sign-in service of that
  access (before 0.9.3-beta.8: the shared PointT account pause). The pause also
  applies during setup retries, with or without retained runtime data. The reported delay is honored in full, from seconds or an HTTP date,
  with a minimum of 60 seconds and a safety bound of 24 hours. Without a usable
  value, 300 seconds apply. The pause survives Home Assistant restarts for the
  same saved cloud access; see [cloud pauses](cloud-pauses.md). Since
  0.9.3-beta.8 the additional cloud devices (Bacon) have their own pause: a
  rate limit of that cloud never pauses the heating polling, and a rate limit
  of the heating cloud never pauses those devices. The sign-in service has its
  own pause too: a rate limit of either cloud never holds back the token
  renewal, and a rate limit of the sign-in service holds back only the renewal.
  Both clouds go on with the current access token while it is valid; after
  that their requests wait for the pause without starting their own, and the
  heating polling counts no rate limit and raises no repair for it.
- A delayed refresh from a previous sign-in cannot overwrite replacement
  credentials or update a removed config entry.
- The config entry's update listener schedules reloads for replacement
  credentials, changed gateway/device selection, brand or polling profile.
  Ordinary token rotation and notification preferences do not reload it.
  Explicit unchanged reconfiguration still runs rediscovery. Repair flows
  schedule one reload, avoiding a second reload from the listener.

I replaced the deprecated reload helper behind the Home Assistant 2026.12
warning. Tests verify the absence of that warning on the current test version;
this is not a claim of complete compatibility with an unreleased HA version.

### Sign-in renewal since 0.9

- Only a definite answer of the sign-in service ends a sign-in: the OAuth
  errors `invalid_grant`, `invalid_client`, `unauthorized_client` and
  `unsupported_grant_type`. A refusal without such a code, for example an HTML
  page of a firewall or an empty body, counts as a temporary failure.
- After a temporary failure of a renewal (no answer, server error, unreadable
  answer, such a refusal), the next renewal waits 30 seconds, doubling with
  every further failure up to 10 minutes. Requests in between fail at once
  without contacting the sign-in service. They count as "no connection", not
  as a failure of the gateway or of single readings, so no single-reading
  fallback starts and the remaining batches of the cycle are skipped.
- The access token is renewed ten minutes before it ends (0.9.2; before: two
  minutes). A request that finds the renewal due goes on with the current
  token, and the renewal runs once in the background. If it fails or is slow,
  the requests are not affected; the next attempt follows after the wait above,
  but at the latest halfway to the end of the current token. In the last 30
  seconds of the token a request waits for the renewal as before. A token the
  cloud refused is never reused, and the rotation of the refresh token and the
  rule that it is presented once per attempt stay as they were.
- The token request is never given up sooner than after 90 seconds. A
  renewal in the background, while the current token still works,
  waits longer: the remaining lifetime less two minutes, at most five minutes.
  Connecting stays limited to 10 seconds. A request that could not connect was
  never sent and is repeated up to twice after about 8 seconds. A request that
  was sent but got no answer (timeout or a connection broken afterwards) is
  repeated once with the same token after about 12 seconds, with a warning in
  the log. If SingleKey ID then answers `invalid_grant`, it had most likely
  replaced the token in the lost answer: Home Assistant asks for a new sign-in,
  and a repair note explains why. These tries stay inside the one running
  renewal, so no second renewal starts meanwhile.
- A sign-in that was rejected is not submitted again by the same token
  manager. A reload of the entry, a new start of the access or a check in its
  dialog tries the stored token once more.
- A change of account details while a renewal runs, for example choosing the
  first separate cloud device, no longer discards the new token. Choosing
  devices also waits for a running renewal to be saved.
- When Home Assistant stops, it waits up to 45 seconds for a running renewal,
  so that a token the sign-in service already replaced is still saved; before,
  a restart during a slow renewal could leave the old token behind and require
  a new sign-in after the start. While Home Assistant stops, no new renewal
  starts in the background; the current access token lasts until the end.
- A renewal that ends after its access or the whole entry was removed changes
  nothing: it writes no sign-in history and raises no repair note for the
  removed access.
- The token request follows no redirects, so the refresh token and the code
  verifier are only ever sent to the sign-in service itself. Its answer is read
  with a size limit, a refusal across several chunks keeps its OAuth error
  code.
- Every new and every renewed sign-in asks for the same full set of
  permissions as 0.8.x, for both brands. 0.9.0 asked for a smaller set
  without `email`; the sign-in service answered that link with its
  "Misconfigured application" page instead of the sign-in form, so new
  sign-ins could not be completed
  ([#127](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/127)).
  0.9.1 asks for the full set again. A token renewal sends no permissions, so
  existing sign-ins were not affected. The set includes permissions the
  integration never uses; see [stored sign-in data](../SECURITY.md#stored-sign-in-data)
  for what this means for a stored token.
- One unreadable entry of the gateway list, for example a new device without
  an ID, is left out and counted (`gateway_list_entries_skipped` in the request
  metrics) instead of making the whole list unusable.

### Recovery and request cost

I retained the existing polling intervals, bounded read retries, per-resource
pauses and gateway circuit breaker. A synthetic HTTP fixture exercises both
503 responses and dropped connections: three failed polling cycles produce
six HTTP attempts, the five-minute circuit-breaker pause produces none, and
one subsequent successful request restores the same resource without a reload
or reauthentication. These counts describe that fixture, not every installation.

Concurrent expired-token calls share one OAuth exchange. The changes add no
periodic requests or extra discovery pass during ordinary rotation. OAuth
request limits now suppress repeated setup attempts; an explicit configuration
change still causes its intended discovery. No appliance writes are performed
by these recovery tests or by connection recovery itself.

### Connection state and test

Settings → Connections lists every access with its state, for example
"Cloud access (1): connected", "… sign-in required", "… paused until 14:20",
"… not reachable" or "… disabled". Opening an access shows the last successful
request and its polling profile, for the LAN access also the values available
locally, the target interval and whether local values are used. All of this
comes from what the running connections already know; opening the dialog never
starts a request. While the LAN access cannot reach its gateway (not reachable,
or pausing after failed connections), the description and a failed test add a
tip: reserve the gateway's IP address in the router (DHCP reservation) or enter
its host name, so the address stays the same after a router restart. If the
gateway announces itself at a new address, a repair note offers to use it after
a certificate check (see
[a new gateway address](local-setup-dialogs.md#a-new-gateway-address)).

These states, the description and the test result are built on the Home
Assistant server and therefore use its server language (Settings → System →
General), like entity names. If your user profile uses a different language,
the rest of the dialog follows your profile while these texts stay in the
server language.

"Test connection now" reads once on explicit request: the cloud access reads
the gateway list, the LAN access reads its system information and checks that
the same gateway answers. During a pause, or when a sign-in or a new setup is
already known to be needed, nothing is sent and the dialog names that cause.
The result names the answer time or the cause (sign-in, not reachable,
different gateway, certificate changed, pause). Settings stay unchanged; like
any regular request, a rejected answer can start a pause or ask for a new
sign-in, and the request is counted in the diagnostics. Source changes of paired readings are logged at debug level
only, without values or identifiers.

### Remaining limits

The tests use synthetic credentials and a local HTTP server. They do not prove
long-term uptime, the cause of issue #49, or recovery of a physical gateway that
remains unreachable. A process crash, power loss or a lost server response can
still prevent receipt or durable storage of a rotated token. A genuinely invalid
refresh token still requires interactive sign-in.

If a real outage recurs, the useful evidence remains a fresh diagnostic export
before reloading, the time of the outage and whether MyBuderus is affected too.
Tokens and sign-in URLs should not be included. Issue #49 remains open pending
the corresponding physical-installation feedback.

<!-- site:de -->

## Deutsch

Die folgenden Korrekturen aus PR #86 sind in Stable **0.8.2** enthalten und
wurden mit **0.8.2-beta.7** eingeführt.
Die älteren Pakete 0.8.2-beta.6 und 0.8.1 enthalten sie nicht.

Ich habe Tokenwechsel, vorübergehende Verbindungsfehler und die Wiederanmeldung
anhand von [Issue
#49](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/49)
geprüft. Dort sind ein früher abgewiesener Refresh-Token und ein späterer
Ausfall mit ebenfalls betroffener MyBuderus-App beschrieben. Die bisherigen
Angaben belegen weder eine gemeinsame Ursache noch, dass die folgenden
Korrekturen diese konkreten Vorfälle erklären.

### Änderungen

- Gleichzeitige Anfragen teilen eine laufende Token-Erneuerung und deren
  Fehlerergebnis. Wird eine wartende Anfrage abgebrochen, läuft die Erneuerung
  weiter. Hat der Server die Anmeldedaten gewechselt, wird die abgeschlossene
  Antwort trotzdem gespeichert. Nachfolgende Anfragen warten auf dieses
  Speichern, bevor sie den Token erhalten.
- Einrichtungswiederholungen und bewusstes Neuladen verwenden bei unveränderten
  Anmeldedaten dieselbe Tokenverwaltung. Das gilt auch beim Neukonfigurieren
  eines entladenen Eintrags. Die Verwaltung bleibt erhalten, wenn Home Assistant
  die Laufzeitdaten beim Entladen entfernt. Eine laufende Erneuerung wird nicht
  durch eine zweite Anfrage mit demselben Refresh-Token ersetzt. Das Entfernen
  des Integrationseintrags löscht dessen zwischengespeicherte Kontodaten.
- Ein abgewiesener Refresh-Token wird von dieser Tokenverwaltung nicht erneut
  gesendet. Eine neue Anmeldung erzeugt eine neue Verwaltung. Nach einem
  vorübergehenden Verbindungs- oder Dienstfehler bleibt ein späterer Versuch
  möglich.
- Ein Anfragelimit bei der Anmeldung aktiviert die Pause des Anmeldedienstes
  dieses Zugangs (vor 0.9.3-beta.8: die gemeinsame PointT-Pause). Sie gilt
  auch bei Einrichtungswiederholungen und bleibt ohne
  zwischengespeicherte Laufzeitdaten erhalten. Die gemeldete Wartezeit wird als
  Sekundenzahl oder HTTP-Datum vollständig eingehalten, mindestens 60 Sekunden
  und höchstens 24 Stunden. Ohne verwertbare Angabe gelten 300 Sekunden. Die
  Pause bleibt für denselben gespeicherten Cloud-Zugang über Neustarts von Home
  Assistant erhalten; siehe [Cloud-Pausen](cloud-pauses.md).
  Seit 0.9.3-beta.8 haben die weiteren Cloud-Geräte (Bacon) eine eigene Pause:
  Ein Anfragelimit dieser Cloud pausiert nie die Abfrage der Heizung, und ein
  Anfragelimit der Heizungs-Cloud nie diese Geräte. Auch der Anmeldedienst hat
  eine eigene Pause: Ein Anfragelimit einer der beiden Clouds hält die
  Token-Erneuerung nie an, und ein Anfragelimit des Anmeldedienstes hält nur
  die Erneuerung an. Beide Clouds arbeiten mit dem aktuellen Zugriffstoken
  weiter, solange es gilt; danach warten ihre Anfragen auf die Pause, ohne eine
  eigene zu starten, und die Heizungsabfrage zählt dafür kein Anfragelimit und
  erzeugt keine Reparaturmeldung.
- Eine verspätete Antwort einer früheren Anmeldung überschreibt keine neuen
  Anmeldedaten und aktualisiert keinen bereits entfernten Integrationseintrag.
- Neue Anmeldedaten, geänderte Geräteauswahl, Marke oder Abfrageprofil lösen
  das Neuladen über den vorgesehenen Änderungslistener aus. Normale Tokenwechsel
  und Benachrichtigungsoptionen führen zu keinem Neuladen. Bewusst bestätigtes
  Neukonfigurieren startet auch ohne Änderungen eine Discovery. Reparaturen
  planen nur einen Neuladevorgang.

Ich habe die veraltete Neuladefunktion ersetzt, die hinter der Warnung für Home
Assistant 2026.12 stand. Tests prüfen, dass diese Warnung in der aktuellen
Testversion nicht mehr erscheint; das ist keine Behauptung vollständiger
Kompatibilität mit einer noch unveröffentlichten Home-Assistant-Version.

### Token-Erneuerung ab 0.9

- Nur eine eindeutige Antwort des Anmeldedienstes beendet eine Anmeldung: die
  OAuth-Fehler `invalid_grant`, `invalid_client`, `unauthorized_client` und
  `unsupported_grant_type`. Eine Ablehnung ohne solchen Code, etwa eine
  HTML-Seite einer Firewall oder ein leerer Inhalt, gilt als vorübergehend.
- Nach einem vorübergehenden Fehler einer Erneuerung (keine Antwort,
  Serverfehler, unlesbare Antwort, eine solche Ablehnung) wartet die nächste
  Erneuerung 30 Sekunden, nach jedem weiteren Fehler doppelt so lange,
  höchstens 10 Minuten. Anfragen in dieser Zeit scheitern sofort, ohne den
  Anmeldedienst zu kontaktieren. Sie zählen als „keine Verbindung“, nicht als
  Fehler des Gateways oder einzelner Werte: Es starten keine Einzelabfragen,
  und die übrigen Abfragen des Zyklus entfallen.
- Der Zugriffstoken wird zehn Minuten vor seinem Ende erneuert (0.9.2; vorher
  zwei Minuten). Eine Anfrage, die die Erneuerung fällig findet, läuft mit dem
  aktuellen Token weiter, die Erneuerung läuft einmalig im Hintergrund.
  Scheitert sie oder ist sie langsam, bleiben die Anfragen unberührt; der
  nächste Versuch folgt nach der oben genannten Wartezeit, spätestens aber zur
  Hälfte der Restlaufzeit des aktuellen Tokens. In den letzten 30 Sekunden des
  Tokens wartet eine Anfrage wie bisher auf die Erneuerung. Ein vom
  Cloud-Dienst abgewiesener Token wird nie weiterverwendet; der Wechsel des
  Refresh-Tokens und die Regel, ihn je Versuch nur einmal vorzulegen, bleiben
  unverändert.
- Die Token-Anfrage wird nie vor 90 Sekunden aufgegeben. Eine Erneuerung im
  Hintergrund, solange der aktuelle Token noch gilt, wartet länger:
  Restlaufzeit minus zwei Minuten, höchstens fünf Minuten. Der
  Verbindungsaufbau bleibt auf 10 Sekunden begrenzt. Eine Anfrage, die keine
  Verbindung bekam, wurde nie gesendet und wird bis zu zweimal nach etwa 8
  Sekunden wiederholt. Eine gesendete Anfrage ohne Antwort (Zeitüberschreitung
  oder danach abgebrochene Verbindung) wird einmal nach etwa 12 Sekunden mit
  demselben Token wiederholt, mit einer Warnung im Log. Antwortet SingleKey ID
  dann mit `invalid_grant`, hat es den Token sehr wahrscheinlich in der
  verlorenen Antwort ersetzt: Home Assistant fordert eine neue Anmeldung an,
  und ein Reparaturhinweis erklärt den Grund. Diese Versuche laufen innerhalb
  der einen laufenden Erneuerung; währenddessen startet keine zweite.
- Eine abgewiesene Anmeldung sendet dieselbe Tokenverwaltung nicht erneut. Ein
  Neuladen des Eintrags, ein Neustart des Zugangs oder ein Test im Dialog
  versucht den gespeicherten Token noch einmal.
- Ändern sich Kontoangaben, während eine Erneuerung läuft, etwa bei der Wahl
  des ersten weiteren Cloud-Geräts, geht der neue Token nicht mehr verloren.
  Die Geräteauswahl wartet außerdem, bis eine laufende Erneuerung gespeichert
  ist.
- Beim Beenden wartet Home Assistant bis zu 45 Sekunden auf eine laufende
  Erneuerung, damit ein Token, den der Anmeldedienst bereits ersetzt hat, noch
  gespeichert wird; vorher konnte ein Neustart während einer langsamen
  Erneuerung den alten Token zurücklassen und nach dem Start eine neue
  Anmeldung erfordern. Während Home Assistant beendet wird, startet keine neue
  Erneuerung im Hintergrund; der aktuelle Zugriffstoken gilt bis zu seinem
  Ende.
- Eine Erneuerung, die endet, nachdem ihr Zugang oder der ganze Eintrag
  entfernt wurde, ändert nichts: Sie schreibt keinen Anmeldeverlauf und erzeugt
  keinen Reparaturhinweis für den entfernten Zugang.
- Die Token-Anfrage folgt keinen Weiterleitungen. Refresh-Token und
  Code-Verifier gehen so nur an den Anmeldedienst selbst. Seine Antwort wird
  begrenzt gelesen; eine in mehreren Teilen gesendete Ablehnung behält ihren
  OAuth-Fehlercode.
- Jede neue und jede erneute Anmeldung fragt für beide Marken denselben vollen
  Umfang an Berechtigungen an wie 0.8.x. 0.9.0 fragte einen kleineren Umfang
  ohne `email` an; der Anmeldedienst beantwortete diesen Link mit seiner Seite
  „Misconfigured application“ statt mit dem Anmeldeformular, sodass sich neue
  Anmeldungen nicht abschließen ließen
  ([#127](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/127)).
  0.9.1 fragt wieder den vollen Umfang an. Eine Token-Erneuerung sendet keine
  Berechtigungen; bestehende Anmeldungen waren daher nicht betroffen. Der
  Umfang enthält Berechtigungen, die die Integration nie nutzt; was das für
  einen gespeicherten Token bedeutet, steht unter [gespeicherte
  Anmeldedaten](../SECURITY.md#stored-sign-in-data).
- Ein unlesbarer Eintrag der Gateway-Liste, etwa ein neues Gerät ohne Kennung,
  wird ausgelassen und gezählt (`gateway_list_entries_skipped` in den
  Anfrage-Metriken), statt die ganze Liste unbrauchbar zu machen.

### Wiederherstellung und Abfragelast

Die regulären Abfrageintervalle, begrenzten Leseversuche, Ressourcenpausen und
die Schutzpause nach wiederholten Gateway-Fehlern bleiben erhalten. Im lokalen
HTTP-Test führen sowohl 503-Antworten als auch Verbindungsabbrüche nach drei
fehlgeschlagenen Zyklen mit insgesamt sechs HTTP-Versuchen zur fünfminütigen
Pause. In dieser Pause wird nichts angefragt. Eine anschließende erfolgreiche
Antwort stellt dieselbe Ressource ohne Neuladen oder Neuanmeldung wieder her.
Diese Zahlen gelten für den Testaufbau, nicht für jede Anlage.

Die Änderungen fügen keine regelmäßigen Abfragen oder Discovery-Durchläufe
beim normalen Tokenwechsel hinzu. Gleichzeitige Erneuerungen teilen eine
OAuth-Anfrage. Bei einem Anfragelimit werden weitere Einrichtungsversuche
gebremst. Eine ausdrücklich geänderte Konfiguration führt weiterhin zur
vorgesehenen Discovery. Weder diese Wiederherstellungstests noch die
Wiederherstellung der Verbindung selbst führen Schreibzugriffe an der Anlage
aus.

### Zustand und Verbindungstest

Konfigurieren → Verbindungen zeigt jeden Zugang mit seinem Zustand, zum
Beispiel „Cloud-Zugang (1): verbunden“, „… Anmeldung nötig“, „… pausiert bis
14:20“, „… nicht erreichbar“ oder „… deaktiviert“. Beim Öffnen eines Zugangs
stehen die letzte erfolgreiche Abfrage und das Abfrageprofil darüber, beim
LAN-Zugang zusätzlich die lokal verfügbaren Werte, das Zielintervall und ob
lokale Werte verwendet werden. Alles stammt aus dem, was die laufenden Zugänge
bereits wissen; das Öffnen startet keine Abfrage. Solange der LAN-Zugang sein
Gateway nicht erreicht (nicht erreichbar oder pausiert nach fehlgeschlagenen
Verbindungen), ergänzen Beschreibung und ein fehlgeschlagener Test einen Tipp:
die IP-Adresse des Gateways im Router reservieren (DHCP-Reservierung) oder
seinen Hostnamen eintragen, damit die Adresse nach einem Router-Neustart gleich
bleibt. Meldet sich das Gateway unter einer neuen Adresse, bietet eine
Reparaturmeldung nach einer Zertifikatsprüfung an, sie zu übernehmen (siehe
[eine neue Gateway-Adresse](local-setup-dialogs.md#a-new-gateway-address)).

Zustände, Beschreibung und Testergebnis entstehen auf dem Home-Assistant-Server.
Sie erscheinen deshalb wie Entitätsnamen in der Serversprache (Einstellungen →
System → Allgemein). Nutzt dein Benutzerprofil eine andere Sprache, folgt der
übrige Dialog deinem Profil, diese Texte bleiben in der Serversprache.

„Verbindung jetzt testen“ liest nur auf ausdrücklichen Klick einmal: der
Cloud-Zugang die Gateway-Liste, der LAN-Zugang seine Systeminformation mit
Prüfung, dass dasselbe Gateway antwortet. Während einer Pause oder wenn eine
Anmeldung beziehungsweise Neueinrichtung bereits bekannt nötig ist, wird nichts
gesendet und der Dialog nennt diese Ursache. Das Ergebnis nennt die Antwortzeit
oder die Ursache (Anmeldung, nicht erreichbar, anderes Gateway, geändertes
Zertifikat, Pause). Einstellungen bleiben unverändert; wie bei jeder normalen
Abfrage kann eine abgelehnte Antwort eine Pause oder eine Neuanmeldung
auslösen, und die Anfrage wird in der Diagnose gezählt. Quellenwechsel gepaarter
Messwerte erscheinen nur im Debug-Protokoll, ohne Werte und Kennungen.

### Verbleibende Grenzen

Die Tests verwenden synthetische Anmeldedaten und einen lokalen HTTP-Server.
Ein Langzeitbetrieb und die Ursache der Vorfälle aus Issue #49 sind damit nicht
bestätigt, ebenso wenig die Wiederherstellung eines echten Gateways, das
unerreichbar bleibt. Bei einem Prozessabsturz, Stromausfall oder einer
verlorenen Serverantwort kann ein neuer Token weiterhin verloren gehen. Ein
tatsächlich ungültiger Refresh-Token erfordert weiterhin eine neue Anmeldung.

Bei einem erneuten realen Ausfall helfen ein frischer Diagnoseexport vor dem
Neuladen, der Zeitpunkt und der gleichzeitige Zustand der MyBuderus-App.
Tokens und Anmeldelinks gehören nicht in diese Angaben. Issue #49 bleibt bis
zur entsprechenden Praxisrückmeldung offen.
