# Architecture

The local [Bacon foundation](bacon-connection.md) has its own HTTP device list,
MQTT lifecycle and reported-state contract. It shares token refresh with
PointT while keeping device identifiers, state and command handling separate.

Additional-cloud family contracts feed native `water_heater` and `climate`
platforms through their shared identity/freshness layer. Both validate current
field metadata and use narrow shadow patches with reported-state confirmation.

The **PointT climate and hot-water entities from Beta.7** use a separate path:
they combine validated resources from one discovered circuit and write through
the existing serialized PointT preflight/PUT/read-back service. The controls
dialog submits drafts to the same service. These entities introduce no new
discovery paths or regular polling. See [Heating controls](heating-controls.md)
and [PointT hot water](pointt-hot-water.md).

The [token-lifecycle corrections from Beta.7](connection-recovery.md) retain
the account token manager across setup retries and reloads with unchanged
credentials. Cancelling a waiting caller does not cancel a shared refresh;
replacement sign-in credentials cannot be overwritten by an older response.

Bosch/Buderus Home Comfort contains a Home Assistant-independent PointT client in
`custom_components/bosch_buderus_heating/pointt`. That internal package owns
OAuth/PKCE, transport, PointT parsing, batch behavior, and error normalization.
The integration layer owns Home Assistant lifecycle, config flows,
coordinators, devices, entities, translations, repairs, and diagnostics.

```text
Config Flow
    -> TokenManager
    -> PointTClient
    -> DiscoveryService
    -> CapabilitySnapshot
    -> PollPlanner / ResourceStore
    -> Coordinators
    -> EntityFactory
```

The accesses (app account, Open Web API, local access), their layers and the
request gate are described in
[Accesses and the Open Web API](#accesses-and-the-open-web-api).

## Boundaries

- Home Assistant injects its HTTP session; entity code performs no HTTP calls.
- PointT modules have no Home Assistant imports and can be tested in isolation.
- An account and brand form one config entry that may contain multiple gateways.
- Discovery follows bounded, cycle-safe references and runs only on explicit or
  infrequent events.
- For advertised heating circuits, a small catalog of core child paths is read
  even if their parent directory fails. References precede catalog paths, which
  precede other optional probes. Failed probes do not invent capabilities.
- Only curated capabilities become entities; unknown resources stay diagnostic.
- Batch item failures do not discard successful items or last good values.
- A discovered resource returning 404 becomes unavailable until its next valid
  response, with a new attempt at the next regular group poll. Under the Open
  Web API a refused path is stored with the inventory and asked again once a
  day.
- A rate limit opens a global brake and never triggers an individual-request
  storm.
- `assess_control` derives each discovered resource's current write contract;
  UI options, write validation, and diagnostics use the same assessment.
- Control platforms listen for newly eligible resources without replacing
  entity identities or registry preferences.
- Writes validate current metadata and become successful only after read-back.
- Diagnostics never expose credentials, stable personal identifiers, names, or
  raw usage profiles.

The observed resource inventory, user-facing naming rules, dynamic circuit
model, and write-release classification are maintained in
[`resource-catalog.md`](resource-catalog.md).

## Nonessential startup reads

The exact paths, lifecycle events, error policy, timing and comparison with
0.8.0 are documented in [Request behavior and recovery](request-behavior.md).

Functional discovery runs for every selected gateway before supplementary
reads receive one shared 30-second entry budget. Only the exact unused license
endpoint is omitted. Reviewed informational leaves are deferred, never whole
directories. Device product names and installed refrigerant-circuit counts
become static only after a valid read-only scalar response. Writable or
structural surprises retain normal catalog handling; references remain bounded.

`StartupSession` owns memory-only values and pending reads per entry and gateway.
Its state module, `startup_data.py`, owns retry deadlines, path reservations,
gateway fairness and cache lifetime. Consumers use explicit state transitions;
read statuses are immutable and the queue is exposed through a read-only view.
`startup_reader.py` owns supplementary batch requests, deadlines, reply
validation and bounded reference expansion. Both modules are independent of
Home Assistant. The coordinator translates authentication errors, applies the
account brake, records outcomes and merges confirmed snapshots. Sensor code
only retains existing identities and adds recovered entities.

Automatic setup retries retain this state and the account brake. A completed
load followed by reload, a restart, changed options/gateway selection or changed
credentials starts fresh metadata state; ordinary token refresh does not.
No startup value cache is written. The discovered resources are kept per
gateway in `.storage/bosch_buderus_heating.discovery_inventory.<entry>` so that
parts missing at a later start can be noticed and searched again; existing
fault storage is unaffected.
The account brake is retained separately in Home Assistant memory across
explicit reloads as well, so clearing metadata does not bypass a rate limit.
Deleting the entry clears its brake; restarting Home Assistant clears memory.

Recovery runs after a gateway's normal polling work, never after a failed
functional cycle. One entry can claim at most one batch per minute, with a
30-second deadline and at most 30 paths. Gateways rotate, pending paths use
increasing per-path retry delays, and successful reads stop repeating. The
512-path discovery limit and depth-eight limit also constrain supplementary
reads and their references. No immediate GET fallback or automatic network
retry is used for these reads. Authentication refresh and account backoff
remain shared with the regular client.

Metadata timestamps record actual reads. Supplementary success neither
refreshes unrelated measurements nor confirms fault resolution. Sensor
listeners add recovered supported resources once and preserve registered IDs,
names and user enable/disable choices. Diagnostic-only values get no entities.

The local HTTP test models an already initialized gateway with 30 fast values
and two reviewed metadata leaves. It advances one hour of polling and counts
actual requests to a local server, including the 30-path batch boundary:

| Profile | Previous hourly HTTP requests | New hourly HTTP requests | Previous metadata path reads | New metadata path reads |
| --- | ---: | ---: | ---: | ---: |
| Standard | 64 | 60 | 8 | 0 |
| Cloud-friendly | 32 | 30 | 4 | 0 |

This measures steady polling after successful startup, not startup cost or
a physical installation. Smaller batches can carry metadata without needing
an extra HTTP request; in that case only requested paths and response size
decrease. Read-only product and circuit-count values no longer repeat 96 times
per day in the standard profile or 48 times in the cloud-friendly profile.

## Stable identities

Configuration owner: the existing Home Assistant `entry_id`.

For PointT setups, the entry's current `unique_id` is `{brand}:{digest}`, where
the digest is the first 24 hexadecimal characters of SHA-256 over the brand
and sorted gateway IDs. It is a gateway-list fingerprint, not a verified
stable account subject. Setups using only the additional cloud adapter use
`{brand}:bacon:{account_id}`. These identifiers are unchanged by the plant model.

Gateway device: `(domain, gateway_id)`

Logical entity group: `{kind}:{logical_id}` inside the stable entity key

Entity: `{gateway_id}:{logical_device}:{semantic_key}`

All entities of one gateway share its Home Assistant device. Dynamic logical
groups remain part of stable entity keys and are rendered as name prefixes.
Localized labels, model names, and live API values never participate in unique
IDs. Any future schema change requires an explicit migration and migration test.

## Plant model and device evidence

The separate [gateway identity contract](gateway-identity.md) now provides
strict parsers for original PointT gateway and local system responses, plus
an explicit selected-plant comparison. The [managed local runtime](local-runtime.md)
adds fresh system comparison for initial linking and saved evidence for later
offline starts. Registry ownership remains unchanged.

I introduced `plant_model.py` to distinguish installations, evidenced PointT
devices and functional groups. Its types and grouping operations work without
Home Assistant. The existing gateway adapter supplies the only device in this
first implementation. A heating circuit, hot-water circuit, solar circuit or
even a `/devices/...` resource path cannot establish an additional device.

The coordinator constructs one model per gateway. Device metadata and grouped
entity names resolve their ownership through this model. The current adapter
retains `(domain, gateway_id)` for every resource, including unknown paths.
Account-wide statistics and the separate additional-cloud and wallbox device
adapters keep their existing assignments.

The optional component devices (`component_devices.py`, off by default) are
information devices below the gateway's device, one per place and type number
of the component list (see [system components](system-components.md)). They
own no resource and no entity, so the binding above stays as it is.

`PlantKey` contains the configuration owner's `entry_id` and the stored
target of the system; the gateway is only the identifier of the device. The
older entry format has no targets, so there the gateway ID stands in. `GroupKey`
adds the group kind and the exact reported ID. Sparse numbering and additional
circuits therefore need no fixed slots or renumbering, and the system key stays
the same when the gateway is exchanged.

The inventory groups only paths supplied by the existing resource store.
It holds no live values, write permissions or second discovery cache. The
catalog's path rules classify groups; they do not prove resource availability
or enable a control. `FunctionGroup` and `function_group_for_path` now name
these rules explicitly. The former `LogicalDevice` and
`logical_device_for_path` names remain compatibility aliases.

I chose to keep the existing configuration entry as the lasting owner for
independent cloud and local connections. Disabling that entire entry
will still disable the whole setup. Separate connection settings, startup,
reauthentication and shutdown are implemented. Entry version 4 now activates
the managed cloud runtime and storage migration. Version 4.2 adds managed local
access for a retained target. Minor version 3 holds Open Web API accesses
and binding roles ([entry format 4.3](configuration-storage.md#entry-format-43)).
Device evidence rules are unchanged.

The [local resource layer](local-api-resources.md) provides the complete pinned
K40/MX400 catalog and immutable response contracts. It has no polling loop,
registry effects or cloud aliases. The [local HTTPS client](local-read-client.md)
now connects selected catalog requests to the confirmed resource certificate,
with bounded reads and explicit failure results. The [shared local budget](local-budget.md)
coordinates setup and client admission, retains gateway pauses across restarts
and separates local health from configuration validity. The
[polling service](local-polling.md) adds fair scheduling, bounded discovery and
independent value expiry. Its local source now participates in the managed
runtime. Capability mapping to normal entities remains separate; reported local
write flags never grant write capability.

See [device presentation](device-presentation.md) for the device evidence rule,
area assignment and the requirements for any future assignment migration.

### Plant kind and system components

`plant_model.py` groups resources; it does not say what kind of plant a
gateway runs. That is the job of three newer modules (see
[ADR 0006](adr/0006-plant-model.md)):

- `component_rows.py` parses the component lists (`/system/info` of the
  cloud, `/system/basicInfo` of the local access) into checked rows: type
  number, place, version, product name, hardware type, update type, software
  identifier and article number of the model. Serial number fields are never
  read.
- `plant_detection.py` is pure: from the reported type values, the component
  rows and the hybrid evidence the integration already used it works out the
  plant kind (`heat_pump`, `hybrid`, `boiler`, `ventilation`, `none` or
  `None`) with evidence and conflict codes. Names of components never decide;
  only roles with a basis other than `name` in the component table
  (`system_components.py`) and fixed rules in the code do.
- `plant_inputs.py` connects both to a coordinator: it reads the inputs from
  the cloud's data and resources (including values kept in the discovery
  inventory) and from the local readings, chooses the component list to show
  as the heat generator sensor does, keeps one row `<gateway>:plant` in the
  saved calculated values and offers `current_plant`, `components`,
  `describe`, `set_probe_results` and `plant_diagnostics` to the rest of the
  integration.
- `module_probes.py` is pure: from the component rows and a few reported
  values of a discovery it decides which paths of an area the gateway does
  not list are read in addition (see
  [request behavior](request-behavior.md#targeted-reads)). The discovery
  reads them after every other path; their results go into the stored row
  through `set_probe_results`, for the diagnostics only.

The plant kind changes no name, control or unique ID. It reaches the rest of
the integration in five places only: the heat generator sensor shows it with
the components (`heat_generator_sensor.py`, contract 1 of its attributes,
and a sensor for a plant without a named module); its hybrid evidence counts
for the burner share (`burner_share.py`), so the performance factors of a
hybrid system follow; a boiler without a heat pump gets no performance
factors, and their entries from earlier versions go
(`performance_sensors.py`, `boiler_alone`); it leads to reads (the energy recordings of a heat pump
behind an iCom gateway and the heat pump's own recordings of a hybrid system,
`recordings/gating.py`, see [recordings](recordings.md)), whose entities come
only from answers; and the optional component devices list the components
(`component_devices.py`). A module without a hardware type takes its role
from the component table (`heat_generator.py`). The plant kind is visible in
the diagnostics (block `plant`) and in the stored row. Without a result
(`None`) every consumer behaves as before, except that the performance
factors of a counter with burner energy wait for it.

## Gateway exchange

A replaced gateway continues the same system only after the user confirms it.

Detection uses the gateway list that a cloud source already fetched at its
start; it sends no extra request. When a system's gateway is missing from the
list, exactly one enabled system of that cloud access is missing and exactly
one listed gateway is free (no wallbox, not known to this entry as a binding
or stored identity, not owned by another entry), the repair issue
"Gateway replaced?" appears. A pair the user kept separate is not offered
again. The issue disappears when the old gateway is listed again, when the
system is switched off or forgotten, and when the entry is removed.

Evidence is a fingerprint of the system's device modules from `/system/info`
(heat source, controller, outdoor unit; gateway rows excluded, only hashes
stored). The repair checks the running access's gateway list again and reads
the new gateway twice through it: its metadata and its `/system/info`. If at
least one device module matches, one confirmation is enough. Without a match,
or without stored or reported module data, the repair shows a warning and
requires a second confirmation. If the cloud cannot answer now (rate limit,
connection, sign-in), the repair stops and asks to try later. "Decide later"
changes nothing.

Continuing changes the stored target in place; `target_id` and `binding_id`
stay:

1. The gateway list is checked again: the old gateway is still absent, the new
   one is listed and still free.
2. A plan lists every registry entry of the entry whose unique ID starts with
   `{old_gateway}:` and the device with identifier `(domain, old_gateway)`.
   Nothing changes if a new unique ID or the new device identifier is taken.
   Request statistics and additional-cloud entities keep their IDs.
3. A private journal with the plan and the previous values is saved.
4. The entry stops. If it cannot stop, nothing is changed.
5. Without an await: unique IDs and the device identifier are rewritten and
   the configuration is saved (binding locator, the target's PointT identity,
   `legacy_identity.gateway_id`, the fault notification option). A failure in
   this step reverts the registry changes, and nothing else has changed.
6. While the entry is still stopped: a local access of the target is removed
   with the pending enrollment fence of the options flow, because its token
   and certificate pins belong to the old gateway, and its old local identity
   is dropped. Retained connection-inventory records move to the new unique
   IDs, the fault baseline and the notification dismissals continue under the
   new gateway, the old gateway's discovery inventory is dropped, the exchange
   time is recorded per target, the target's last shown counter sources are
   forgotten (the exchange's counter rule decides alone) and the issue is
   removed.
7. The entry starts again.

Home Assistant saves the registries and config entries with a delay, so a
crash can lose part of the change. The journal therefore records the process
that applied it and is deleted only by a later Home Assistant start that
loaded the complete change from disk: no `{old_gateway}:` unique IDs, the
device identifier and the binding moved. At each start the entry finishes an
existing journal before any source runs, and every part already done is
skipped. If the change cannot be completed (for example a unique ID is taken
meanwhile), the entry does not start, so no source can create entities next to
the old ones; the journal stays and the log names the reason. Entity IDs,
statistics, names, areas and automations therefore stay.

Counters (energy, runtime and start counters with state class `total` or
`total_increasing`) may continue in the heat source or start again with the
new gateway. Within 30 days after the recorded exchange each counter compares
its first values once with its last statistics state from before the exchange:
a value not lower passes, a value below 90 % is a new cycle (for `total` the
exchange time becomes a stored, unchanging `last_reset`), and a slightly lower
value shows no value until the counter reaches the recorded one again. The
decision is stored per entity in the module fingerprint store, so a settled
counter never reads the recorder again; without a recorder or recorded value
the values pass unchanged. A counter still below its recorded value when the
30 days end is shown again from then on, even though it is lower.

## Configuration storage foundation

I added a separate [storage contract and legacy converter](configuration-storage.md)
for independent connections, durable targets and explicit source bindings. It
prepares a version 4 proposal for the active entry format (4.2 since
0.9.0-alpha.1). The
converter preserves the existing cloud selection, credentials, compatibility
identities and user options without saving an entry or touching the registries.
Existing cloud readers and token persistence now use a central access layer.
Shared sessions are keyed by owner and connection; explicit login replacement is
distinguished from ordinary token rotation. A pure change classifier and request
generation tracker support targeted version 4 updates. The managed lifecycle
framework, cloud adapters and native entity attachment are tested with explicit
source contracts. Dependent services are wired as described below. Migration
validation precedes each storage conversion.

### Managed lifecycle preparation

The [configuration storage contract](configuration-storage.md#managed-connection-lifecycle)
now includes a startable version 4 owner and explicit connection-driver contracts.
Independent source jobs, retained entity identities and scoped reauthentication
are exercised through Home Assistant integration tests. A replacement login or
key is saved once the stored account matches or at least one assigned system
is visible; missing systems are named first and then rest
([replacement sign-in](configuration-storage.md#connection-settings-and-replacement-sign-in)).

The [managed PointT adapter](configuration-storage.md#pointt-adapter-in-the-managed-owner)
reuses the existing discovery, polling and confirmed-write coordinator with
gateway-bound clients. Its account resources remain shared, while stopping a
source invalidates pending requests and prevents stale consumers from using a
replacement login. Tests run the actual client against a loopback HTTP server.
Reported wallboxes use their own coordinator in the same connection
scope; their commands and settings hold its polling lock (`wallbox_control`). `SourceUpdates` shares lifecycle guards and poll cancellation between
coordinators while keeping their data models separate. Wallbox polling cannot
hold the heating supplementary-read queue.

The additional-cloud adapter now uses one MQTT session per cloud connection and
a guarded access view per enabled device. Its claiming client shares token
refresh, rate limits and HTTP concurrency with PointT. Individual device changes
preserve peer devices and PointT sources; a replacement login retires all old
access views. The existing family entities consume a small `BaconAccess` protocol,
so their model rules remain independent of connection ownership. Tests use a
loopback HTTP server and MQTT 5 WebSocket broker.

The [native platform lifecycle](configuration-storage.md#native-entity-attachment)
now reuses each platform's existing builders through a small `PlatformScope`.
Replacing a source recreates only its entity objects while the HA registry keeps
their IDs and customizations. Old objects retain their stopped access view.
Request metrics remain separate per cloud connection, with the existing login's
legacy IDs preserved. No additional HA device is introduced for statistics.

The [dependent services](configuration-storage.md#diagnostics-notifications-repairs-and-dialogs)
now use current source ownership too. Diagnostics describe connections and
targets with numbers valid only inside that export. Fault notices retain an
unconfirmed baseline across missing access, including an offline restart.
Repairs change one cloud connection's polling or rediscover one source.
Controls, holidays and schedules reject drafts from a replaced source.
The [prepared storage transition](configuration-storage.md#prepared-storage-transition-and-offline-rehearsal)
now validates and applies a proposal in one HA entry update, preserving registry
identities and local fault stores. Offline rehearsal covers the captured
installation with substituted credentials. The [regular HA dispatch](configuration-storage.md#regular-ha-setup-and-migration-dispatch)
is connected and tested with the active version 4. The setup flow advertises
that version and runs these paths without a test override. The
[cloud management dialogs](configuration-storage.md#cloud-management-dialogs)
now support new setup, verified reconnection, device selection and polling
profiles. Additional parallel app account sign-ins remain temporarily blocked
because a stable authenticated account identity is not yet established; an
Open Web API access is a kind of its own (at most one per entry). Existing
target ownership and exact provider identities govern reconnection.

## Accesses and the Open Web API

A system is reached through up to three kinds of access: the app account
(SingleKey ID, kind `singlekey_cloud`, adapters `pointt` and `bacon`),
the Open Web API (kind `open_web_api`, adapter `open_web_api`, resource
family `pointt`, a key of the user's own) and the local access (kind
`k40_local`, markers `local_access` and `icom_access`). "Cloud access" is
the umbrella term for the app account and the Open Web API. Each system uses
at most one cloud access, alone or together with its local access; that gives
the five operating modes L, AL, OL, A and O. One entry may hold an app account
and an Open Web API access at the same time (for example room controllers
through the app account and a K30/K40 through the Open Web API); a gateway
belongs to one entry only. User-facing rules: [Open Web API](open-web-api.md)
and [Which access suits me?](access-guide.md).

### Layers

```text
Entities          sensor/number/select/climate …: scheme(), DeviceFacts, neutral reasons
   ▲  CoordinatorView: data, offers(path), reasons · ControlContext with ViewCapabilities
Coordinator       runs the ReadPlan; known / offered / read paths; writes with WritePlan
   ▲  ResourceClient (read / query / write) + PlantAccess
Polling policy    read_plan.py: ReadPlan per kind × profile; apply_read_plan(plan, path_counts, quota)
   ▲
Runtime source    managed_cloud_source.py: gateway list → coordinator → inventory and fault hand-over
   ▲
Provider          open_web_api/provider.py, pointt/…: capabilities, discovery, identity, gate policy
   ▲  GateTicket
Request gate      gcra.py + request_gate.py (pure core) · request_gate_store.py (store adapter)
   ▲
Transport         cloud_http.py: HA session, timeouts, SecretValue, problem+json; rules per provider

Across: access_types.py (registry, data only) · plant_access.py · ConnectionRuntime
        storage_compat.py · access_commands.py (commands of all flows) · REPAIR_SPECS
```

- Every request to the Open Web API needs a `GateTicket`; the transport
  refuses a request without one (R-3).
- Coordinator, entities and the write path ask `offers()`,
  `ViewCapabilities` and `scheme()`, never the kind of access (R-4).
- `open_web_api/`, `gcra.py`, the core of `request_gate.py` and
  `plant_access.py` import nothing from Home Assistant (R-15).
- Under the Open Web API the coordinator intervals come from `ReadPlan` and
  `apply_read_plan` (see [ADR 0007](adr/0007-read-plan-with-request-quota.md));
  the levels of the request gate are a safety net, they change no interval.

### Access registry and plant_access()

`access_types.py` holds `ACCESS_TYPES`, one frozen row per kind of access:
data only, no functions, no Home Assistant imports. Behaviour is registered
apart from it: credential checks and driver factories in
`access_behaviors.py`, dialog steps by name in the flows (`credential_step`,
`reauth_step`). `configuration.py` validates credentials through this
mapping, without a branch per kind.

| Field | `singlekey_cloud` | `open_web_api` | `k40_local` |
| --- | --- | --- | --- |
| `role_in_plant` | cloud | cloud | local |
| adapters (family) | `pointt` (`pointt`), `bacon` (`bacon`) | `open_web_api` (`pointt`) | `k40_local` (`k40_local`) |
| identity namespaces | `pointt_gateway`, `bacon_device` | `pointt_gateway`, `open_web_api_gateway` | `local_system_gateway` |
| `seniority` | 10 | 20 | – |
| `min_minor` | 1 | 3 | 2 |
| `live_options` | – | `key_expiry`, `key_validity` | `local_fast` |
| limits | `max_global=1` | `max_per_entry=1` | – |
| `local_handover` | yes | no | – |
| `offered` | yes | no until the Open Web API is switched on | yes |

`offered` is the feature switch: only the dialogs read it. A stored entry
with an Open Web API access always loads. Once a row was offered publicly, it
is only switched dark, never removed.

`plant_access(snapshot, options)` in `plant_access.py` is a pure function of
the stored configuration. Per target it returns a `PlantAccess`:
`active_cloud` (at most one cloud binding: binding and access switched on,
role missing or `primary`), `local` (at most one local binding), `dormant`
(stored bindings that rest, with their reason), `conflict`, `cloud_state`,
`view_mode` (`cloud`, `local_plant`, `icom_tree`, `none`),
`keep_descriptions` and `reason`. Two active clouds can only appear after a
downgrade or a restored backup: the kind with the smaller `seniority` serves
the system (the app account), the other rests, and the reason is
`two_cloud_accesses`; loading saves nothing. A binding with an unknown role
rests. `ConnectionRuntime` evaluates `plant_access` in its generation fence
(`arbiter_epoch`) and starts only `active_cloud` and `local`; resting
bindings send no request.

### Request gate

`RequestGate` (`request_gate.py`) is the one owner of the daily requests,
pauses and cooldowns of a cloud with a quota. Producers set a purpose
(`write`, `explicit`, `poll_core`, `poll_settings`, `discovery`,
`recording`, `probe_user`, `probe_recovery`, `unclassified`); every
request is admitted with `async with gate.admit(scope, path, method, purpose)`.
`scope` is a gateway, or an access for the endpoints of the platform
(`GET /gateways`). An admission checks, in this order: the positive list
(else `PathNotOffered` without a request), the pauses of access and gateway
and the cooldown of a written path, purpose and level against the own request
book, single flight per scope (`write` first, at most 16 waiting, a read waits
at most 30 s), and the burst bucket. A request not admitted raises
`RequestDeferred`: nothing is sent and the old values stay.

The core mirrors the daily rule of each gateway as a GCRA bucket (`gcra.py`)
and aligns it with every usable `RateLimit` header. Own requests stay below
0.8 q in 24 hours, reads end at 0.75 q, discovery at 0.2 q. Levels: normal
from 0.30 q, low, critical, exhausted below 0.05 q, with hysteresis. After
every start a scope is "unknown" until a usable header arrives. The policy
of the Open Web API (`open_web_api/policy.py`) supplies positive list, PUT
list and thresholds through the registry row; without a policy the gate is a
single flight only. `request_gate_store.py` persists its state
([stores](configuration-storage.md#stores)).

### ACCESS_MATRIX and recommend()

`access_matrix.py` (no Home Assistant imports) holds the constellation
matrix as data: `ACCESS_MATRIX` names for each gateway class which of the
five modes it supports and, when not, why (`no_local_access`,
`not_offered`, `rejected_by_open_web_api`); `offered_modes()` reads it.
`recommend(GuideAnswers)` gives the recommendation of the guide **Not sure
which access? Click here** from the three answers (gateway, in the heating
app, same home network). The setup dialog (`access_guide_flow.py`), the
[access guide](access-guide.md#the-recommendation) and the compatibility
column use the same data; tests check the recommendations against a
hand-written table, not against the matrix itself.

### Glossary

The words of the user interface and their forbidden variants live in
`access_matrix.GLOSSARY` (German and English, one meaning each). The wording
test (`tests/test_public_wording_gate.py`) checks every translation and the
published documentation with its patterns. Internal terms of the code:

| Term | Identifier | Meaning |
| --- | --- | --- |
| entry | `ConfigEntry` | one Home Assistant entry with accesses, targets and bindings |
| access | `connection` | one sign-in or key of one kind |
| kind | `kind` | a row of `access_types.py` |
| marker | `marker` | tells accesses of one kind apart (`local_access`, `icom_access`) |
| adapter, family | `adapter`, `family` | protocol of a binding; resource namespace several adapters share |
| target | `target` | a system (a gateway with its devices) |
| binding | `binding` | access × target × adapter, with `enabled` and optional `role` |
| active cloud | `PlantAccess.active_cloud` | the one cloud binding that serves a system |
| dormant | `PlantAccess.dormant` | stored, never started, sends nothing |
| seniority | `seniority` | rank of a kind in a conflict; the smaller number wins |
| request gate | `RequestGate` | admission per gateway (and per access for the platform) |
| budget | – | quota, request book and level of a gateway together; "daily requests" in the user interface |
| polling plan | `ReadPlan` | intervals per kind × profile; "polling" in the user interface |
| blocked | `blocked_by_access` | readable, not writable through the active access ("not changeable through this access") |
| without source | `no_source` | no configured access of the system supplies the path; the entity stays, `unavailable` |

### Architecture decisions

- [ADR 0001](adr/0001-project-identity-and-license.md): repository, domain,
  display name and MIT license.
- [ADR 0002](adr/0002-client-boundary-and-config-entry.md): separate client
  package; superseded by ADR 0005.
- [ADR 0003](adr/0003-capabilities-polling-and-state.md): curated
  capabilities, batch-first polling groups.
- [ADR 0004](adr/0004-writes-enums-and-data-safety.md): every write is
  validated, sent, read back and compared; unknown enum values stay
  `unknown`.
- [ADR 0005](adr/0005-internal-pointt-client.md): the PointT client lives in
  this repository without Home Assistant imports.
- [ADR 0006](adr/0006-plant-model.md): one pure resolver for the plant kind.
- [ADR 0007](adr/0007-read-plan-with-request-quota.md): `ReadPlan` per kind
  with a share of the quota of the Open Web API (0.6 under O, 0.25 under OL).

Accesses, targets and bindings stay in the 4.x format of the entry; config
subentries are not used, because they have no reauthentication, reload the
whole entry and delete their entities with them.

### Architecture rules

Static rules, enforced by tests (AST lint, import and class checks):

| Rule | Content | Test |
| --- | --- | --- |
| R-1 | Literal values of kinds, adapters and markers only in `access_types.py`, `access_matrix.py`, the migration modules, `storage_compat.py` and translations; existing places stand in a frozen list that only shrinks | AR-01, `tests/test_access_registry_rules.py` |
| R-2 | Only `ConfigurationSnapshot`/`ConfigurationManagement` read `connections`, `targets` and `bindings` from the entry (frozen list) | AR-02, `tests/test_access_registry_rules.py` |
| R-3 | No `aiohttp` import in `open_web_api/`; the transport refuses a request without `GateTicket` | AR-03, `tests/test_request_gate.py` |
| R-4 | Coordinator, entities and write path never branch on kind or provider class; platforms import nothing from `open_web_api/` | AR-04, `tests/test_capabilities.py` |
| R-6 | Every repair ID stands in `REPAIR_SPECS` and has English and German texts | AR-06, `tests/test_repair_specs.py` |
| R-7 | `RequestDeferred` is no `TransportError`; every catcher of `TransportError`/`RateLimited` is listed | AR-07, `tests/test_error_taxonomy.py` |
| R-15 | No `homeassistant` import in `open_web_api/`, `gcra.py`, the core of `request_gate.py` and `plant_access.py` | AR-15, `tests/test_open_web_api_architecture.py` |

Behavioural rules are invariants (INV-x) and are tested as such.

### Traceability

Each test of this work starts its docstring with the IDs of the test catalog
it covers (for example `"""OA-U-03: …"""`, `AR-01`, `CH-…`, `MOD-…`).
`tests/helpers/runtime_rule.py` reads them (`catalog_ids`); a test with a
catalog ID may not wait in real time (AR-12), and
`tests/test_open_web_api_infra.py` rejects unknown ID forms. Mutants of each
package are listed in `tests/mutants/<package>.json`.

### Debt register

| Debt | Why it exists | Removal |
| --- | --- | --- |
| Legacy loader: a copy of the loaders of 0.9.5 and 0.9.6-beta.1 (`tests/helpers/legacy_loader/`), and the downgrade with the old code in a separate process | proves that these versions still read every entry this version writes | after the end of the return path |
| `storage_compat.py`: projections of entry, inventory, counter rows and descriptions, `RULES` with the released versions that need each rule | the return path to 0.9.5 and 0.9.6-beta.1 | each rule goes when no version in its `needed_by` is a version one can go back to; the module goes with the last rule |
| Transitional structures: the mark `local_plant`, `ADVERTISED_MINOR = 2` in the setup flow (K06), upgrade fixtures from `v0.9.5` and `v0.9.6-beta.1`, the reserved binding `role` while unused | the released versions read them or need them absent | after the end of the return path |
| Frozen lists of R-1 and R-2 | existing literal values and direct readers of the entry | they only shrink; each place leaves when its code is touched |
| App account on `RequestGate` | the app cloud does not go through the request gate yet; it keeps its own transport brake and coordinator pause | a package of its own, not part of the Open Web API work |

The return path ends with the first stable version after the stable 0.9.6;
until then the legacy loader test runs in every suite.

## K30 and K40 in the Open Web API

The Open Web API serves K30/K30RF (MX300) through the specification
`k30-web` and K40/K40RF (MX400) through `k40-web`. Both are pinned in
`scripts/api_spec/PIN.json` (commit, `info.version`, SHA-256, Apache-2.0)
and generated into `open_web_api/_spec_k30_web.py` and `_spec_k40_web.py`.

| | `k30-web` | `k40-web` |
| --- | --- | --- |
| `info.version` | v16.00.01 | v16.00.01 |
| Operations | 370 (360 GET, 10 PUT) | 379 (369 GET, 10 PUT) |
| Paths only in this specification | none | 9 (all GET, below) |
| PUT templates | 10 | the same 10 |
| Write limits | as below | the same |
| Daily rule (`default`) | 1,000 in 86,400 s | 1,000 in 86,400 s |

GET paths only in `k40-web`:

| Path | Area |
| --- | --- |
| `/gateway/eth/ip/ipv4` | gateway network |
| `/gateway/eth/mac` | gateway network |
| `/gateway/update/report` | gateway update |
| `/gateway/update/status` | gateway update |
| `/heatSources/sensors/evaporatorTemp_tl1` | heat source sensor |
| `/system/powerLimitation` | power limitation |
| `/system/powerLimitation/active` | power limitation |
| `/system/update/report` | system update |
| `/system/update/status` | system update |

Write limits of the 10 PUT templates, the same in both specifications
(`x-rate-limits`; changes per time):

| PUT template | Limit |
| --- | --- |
| `/dhwCircuits/{id}/charge` | 2 / 28,800 s |
| `/dhwCircuits/{id}/chargeDuration` | 2 / 1,800 s |
| `/dhwCircuits/{id}/operationMode` | 2 / 7,200 s |
| `/heatingCircuits/{id}/cooling/operationMode` | 2 / 7,200 s |
| `/heatingCircuits/{id}/manualRoomSetpoint` | 10 / 9,000 s |
| `/heatingCircuits/{id}/operationMode` | 2 / 7,200 s |
| `/heatingCircuits/{id}/suWiThreshold` | 2 / 86,400 s |
| `/heatingCircuits/{id}/suWiSwitchMode` | 2 / 86,400 s |
| `/heatSources/additionalHeater/operationMode` | 1 / 3,600 s |
| `/system/awayMode/enabled` | 2 / 1,800 s |

The positive list follows the catalog of the gateway type: for a K40 it
accepts the nine paths above, for a K30 it does not, so a K30 never requests
them. The write limits are shown and documented only; a setting is held back
only when the gateway reports that it has no changes left.
