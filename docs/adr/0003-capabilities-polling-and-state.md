# ADR 0003: Capabilities, polling, and state

- Status: Accepted
- Date: 2026-08-16

## Decision

Discover actual resource references and match them against a curated capability
catalog. Do not infer capabilities from marketing model names and do not expose
every unknown resource as an entity.

Poll batch-first in fast, control, energy, slow, static, and discovery groups:

- fast operating values every 60 seconds;
- writable settings and energy counters every 5 minutes;
- runtime counters and other slow diagnostics every 15 minutes;
- static values only during startup discovery.

Discovery processes the reference tree in batches of at most 30 paths.
Runtime polling combines all groups due in the same cycle before it
splits the paths into batches of at most 30; only the fault sources are read
together in a first batch of their own, so a failing reading elsewhere never
fails them with it. A typical installation should need
one request per minute plus the less frequent additional batches and remain
well below 5,000 HTTP requests per day. Preserve successful batch items and
per-resource last-good state with explicit freshness.

Paths explicitly referenced by PointT are fully processed first, followed by
the core heating-circuit catalog, then other optional path probes.
Each discovery call submits only one batch; a malformed
envelope triggers individual reads only for that batch. Every recoverable
malformed or 5xx item can receive one logical individual read. Discovery has no
shared 30-item fallback budget or consecutive-path-failure cutoff. Optional
probes cannot spend the path budget while advertised references remain queued.
If an optional probe reveals new references, they take priority over the next
optional batch. `403`, `404`, and `406` items never cause an individual fallback.
Authentication failures and request-wide service or connection errors stop the
run, including during individual fallback; `429` stops discovery through the
account-wide backoff. The depth and 512-requested-path bounds remain protection
against malformed or cyclic graphs and are reported as incomplete discovery.
Transport retries are counted separately from logical resource reads.

For each advertised or successfully discovered heating-circuit directory, the
core catalog requests `operationMode`, `manualRoomSetpoint`, `controlType`,
`temperatureLevels`, `temperatureLevels/comfort2`, and `temperatureLevels/eco`.
These resources are addressed independently of the circuit directory. An
unreadable circuit or temperature-level directory therefore does
not prevent a child read. Circuit IDs come from the resource tree; discovery
never guesses additional circuit numbers. Duplicate paths are read once, and
an advertised reference takes priority over a previously scheduled catalog
path. A catalog result still needs successful parsing and its own valid write
metadata before it can supply a control.

The catalog adds at most six direct candidate paths per advertised circuit,
minus paths already reported by PointT. Successful containers may reveal
further references, still within the global discovery bounds. The separate
catalog priority can add partially filled startup batches. Runtime cadence is
unchanged; only successfully discovered dynamic resources join their normal
polling groups. A transient 404 no longer removes such a resource from a day's
polling, but it never causes an immediate retry request.

The initial live K40 profile contained 94 readable resources and used eight HTTP
requests with the discovery strategy at the time of capture. Separating
reference and optional batches can add partly filled batches; the current count
is available in diagnostics. Its runtime groups contain 20 fast, 20 control,
4 energy, 9 slow, and 41 static resources. With coinciding due groups combined,
normal operation uses about 1,728 HTTP requests per day; retry traffic is not
included in that baseline.

The observed K40 advertises `/heatSources/emon` but returns HTTP 403 for that
container even though its four documented counter children are readable. The
discovery layer may seed only those known children when it sees this exact
opaque reference. It must not guess arbitrary paths for other containers.

## Consequences

Discovery is bounded and runs once per integration load. A reload is required
after the physical system gains or loses a circuit. Parts that were discovered
at an earlier start but are missing now are an exception: the integration keeps
the discovered resources per gateway in local storage and searches the missing
subtrees again with the same bounded discovery, 5, 15 and 60 minutes after the
start and then every six hours until one day has passed. Without stored
resources, a root that ended with a temporary error is searched again on the
same schedule. A search waits for a working cycle; a rate limit, no answer or
a 5xx failure of the whole cloud postpones it without using an attempt; an
HTTP 5xx answer for a missing path uses one; other errors never block the regular poll. After
24 postponements in a row (an answered search starts the count anew) the series
ends until the next start, which still expects the parts. A part still missing after the last search is no longer expected at the
next start.
Registry entries of missing parts are never removed.

If the gateway list or the first discovery fails with a temporary error and a
saved inventory of at most 30 days exists for every selected gateway, setup
completes with that inventory instead of raising `ConfigEntryNotReady`. All
entities exist and stay unavailable; no stored value is shown as current and
writes are rejected. The regular poll reads the stored paths, and after the
first working cycle one discovery compares the inventory with the system,
repeated on the same schedule if it fails. In a managed setup, an answered
gateway list without the gateway (also an empty one) is treated the same way
for the display, with the reason `gateway_not_listed`; without a usable
inventory the local readings are shown, and the gateway-exchange question is
decided from the list as before. A rejected sign-in still starts
reauthentication; without a usable inventory setup is retried as before. `429` pauses all cloud
polling according to `Retry-After`, honored in full with a minimum of 60 seconds
and a safety bound of 24 hours (see [cloud pauses](../cloud-pauses.md)); if the
server omits the header, the default pause is five minutes. A failed batch preserves last-good
values, and a partial cycle keeps successful earlier batches. After one failed
batch, at most five central operating paths are read individually; `429` never
triggers this fallback. Three consecutive complete gateway failures open a
five-minute circuit breaker.

Resource failures remain local. A `404` on a previously discovered resource
marks its snapshot stale and unavailable, but it remains eligible for the next
regular poll of its group. There is no immediate individual retry or 24-hour
pause for that resource. A valid response restores the same entity without a
restart. A fresh value thus suppresses repeat reads until it ages, while an
error permits the next requested read. Home
Assistant retains its existing background polling intervals and global backoff.

Paths that never returned a resource are not added to regular polling by the
catalog. The existing optional fault-resource placeholders retain their
24-hour pause after an initial `403` or `404`. For previously discovered
resources, a second consecutive `403` pauses the path for 24 hours, and a `504`
pauses it for 15 minutes. The fault sources are paused for a `504` only when
other readings of the same cycle answered; otherwise they are read again in
the first cycle that answers. When every item of a request with several items
answers with a server error, the gateway itself does not answer: no path is
paused and no single read follows; the circuit breaker handles the outage.
A later successful read clears the pause. Each resource stores its last
successful and attempted timestamps, value source, freshness, sanitized error
category, and consecutive failure count. Entity availability is therefore
resource-specific.
