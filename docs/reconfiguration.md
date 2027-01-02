# Reconfiguration and resource rediscovery

Bosch/Buderus Home Comfort discovers the resources of the selected heating system
dynamically during initial setup and whenever the integration is reloaded. A
new discovery is useful after a firmware update or after changes to heating
circuits, domestic hot water, heat generators, or gateways.

## Operating the appliance or reconfiguring the integration

**Configure > Operate appliance** opens the everyday controls dialog. It does
not change the selected gateways or trigger rediscovery. **Reload values** in
that dialog uses the latest cached polling results; it is not an integration
reload or a new cloud request. See [Heating controls](heating-controls.md).

An entry in the current format (every new entry, and every entry converted from
the older format) manages its gateways, polling and searches under the gear icon
(**Configure**):

- **Connections →** the app account **→ Search and select devices** selects
  the gateways and other cloud devices used through it. Deselecting stops
  their queries and keeps their entities.
- **Connections →** the cloud access **→ Polling frequency** chooses the
  polling profile; a local access has **Local polling frequency and status**
  and, for a K40/MX400, **Fast reads (10 s)**, which changes without a restart
  of the access (see [local polling](local-polling.md#fast-reads-10-s)).
- **Connections →** the Open Web API has its own menu for its gateways, its
  polling and its key (see
  [the settings dialog](dialogs.md#the-open-web-api-under-connections)).
- *Change the cloud access of a system* moves one system between the app
  account and the Open Web API (see below).
- **Search the system again** in the main menu searches every system once more
  for parts and readings, without a reload (see below).

For such an entry **Reconfigure** in the three-dot menu only says where these
settings are (**Configure → Connections**) and changes nothing. Ordinary token
renewal does not reload the integration;
[connection recovery](connection-recovery.md) keeps the shared token manager
across setup retries and reloads when credentials still match.

## Older entries: Reconfigure

An entry that has not been set up since an update from a version before 0.9.0
(for example because it is disabled) is still in the older format. Only for
such an entry the **Reconfigure** menu manages the gateway selection and
polling profile and reloads its resources:

1. In Home Assistant, open **Settings → Devices & services**.
2. Find **Bosch/Buderus Home Comfort**.
3. Open the three-dot menu on the integration card.
4. Select **Reconfigure**.

Home Assistant first loads the current gateway list from the PointT cloud. The
next dialog lets you review the app brand, selected gateways, and polling
profile. Select **Submit**, even if no setting needs to change: the integration
reloads and reads the complete resource tree for every selected gateway. Newly
added supported values become entities. Registry entries belonging to
deliberately deselected gateways are removed. Changing between Bosch and
Buderus requires a new SingleKey ID sign-in because the two brands use
different OAuth configurations.

Once the entry is set up, it is converted to the current format, and the
settings above are under **Configure → Connections**.

## Search the system again

Entries in the current format offer **Search the system again** in their
options.
It searches the system once more for parts and readings without a reload:
every running cloud access plans one discovery with its next regular update,
and every running local access searches its resources again in its usual
search slots. An iCom system read in full through its local access (without
a cloud account, or with its cloud access removed or switched off) searches
through that access: the same discovery as through the cloud, read from the
gateway. An iCom access beside a running cloud searches its circuits again
and asks the readings it did not offer before once more, at once: also the
readings missing only for now and the readings it reads for the cloud that
it refused. The search keeps to
the usual limits for requests. It never
removes an entity: a reading it does not find again stays and keeps being
read until its own answer says it is gone. While requests are paused (for
example after the cloud asked for a pause, or while the local read budget
pauses), while a search is already running, or when no access is ready, the
dialog says so and starts nothing.

A heating circuit, hot water circuit or solar circuit fitted later is also
found without this action: the lists of these circuits are read once an hour,
and a new entry in one of them plans the same search by itself, within the
same limits. Between two such searches there are at least six hours; a
circuit that disappears from its list starts nothing.

## Change the cloud access of a system

Each system uses at most one cloud access: the app account or, for a
K30/K30RF or K40/K40RF gateway, the Open Web API. To move a system to the other
kind, open **Configure → Connections →** the access, then *Change the cloud
access of a system*. Choose the system and the new kind, sign in or enter the
key, and read the page *What changes*: which controls become changeable, not
changeable through this access or lose their source, how often the values
update before and after, which settings have limits and which devices stay
with the app account.
Confirm with *Change now*; if the previous access serves nothing else
afterwards, the confirmation can also remove it. One system changes at a time.
Entities, entity IDs, history and automations stay. If the new access shows no
values within an hour, a notice says so. See
[Change to the app account](open-web-api.md#change-to-the-app-account).

## Replace the key of the Open Web API

When the developer portal no longer accepts the stored key, the entry shows
**Open Web API: new key needed** under **Attention required**; enter a new key
there ([Renew the key](open-web-api.md#renew-the-key)). Before the key expires,
replace it under **Configure → Connections →** the Open Web API *→ Key*; the
same form corrects the validity you entered. The selected systems, their
entities and their history stay. Revoke the old key in the portal afterwards
([Revoke a key](open-web-api.md#revoke-a-key)).

## Polling profiles

| Profile | Operating values | Controls and energy | Slow counters |
|---|---:|---:|---:|
| Standard | 1 minute | 5 minutes | 15 minutes |
| Cloud-friendly | 2 minutes | 10 minutes | 30 minutes |

Static information is read during setup and is not polled regularly. Reviewed
supplementary leaves have their own phase after functional discovery; failed
reads can recover later without a reload. "Once" means one accepted read per
integration load. An explicit reload starts a fresh metadata session, while an
automatic retry of unfinished setup preserves it when the configuration and
credentials are unchanged. An existing account rate-limit pause survives both.
See [Request behavior and recovery](request-behavior.md) for exact paths,
retry delays and limits. The table belongs to the app account; the Open Web API
reads less often
([How often the values update](open-web-api.md#how-often-the-values-update)).

Both profiles use batch requests, partial-failure handling, backoff, negative
caching, and a circuit breaker. The cloud-friendly profile is intended for
installations where the PointT cloud repeatedly reports rate limits.

## Repair notifications

After three rate limits that the cloud reported within 24 hours, the
integration creates a notification under **Settings → System → Repairs**. The
offered repair flow switches the affected cloud access to cloud-friendly
polling; only that access reconnects, other connections stay active (an entry
in the older format reloads). Requests that a running pause held back
before they were sent do not count. With the cloud-friendly profile already in
use, the notification is not created, because the repair would change
nothing; the pauses themselves still apply.

Invalid credentials are not treated as a rate limit. Home Assistant then
shows the entry under **Attention required** with a button that starts the
sign-in again (not the **Reconfigure** menu described above). The same sign-in
is under **Configure → Connections →** the app account **→ Sign in again**. For
the Open Web API the entry shows **Open Web API: new key needed** instead (see
above).

When the gateway of a local access answers at a new address (for example after
a router restart), a note **Local gateway found at a new address** offers to use
it. The gateway was recognized by the certificate confirmed during setup, with
one TLS handshake and without the token. Turn on the switch and submit to save the
address; the certificate is checked once more right before. The token and the
certificate stay, so no new sign-in is needed. The note disappears on its own
when the access reaches its gateway again or Home Assistant restarts. Details
are in [a new gateway address](local-setup-dialogs.md#a-new-gateway-address).
