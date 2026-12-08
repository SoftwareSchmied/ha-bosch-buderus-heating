# Start counters

The integration shows the general start counter `/heatSources/numberOfStarts`
and the start counters of the single heat sources. Each counter stays tied to
its own resource: the integration does not assume that all heating systems
return interchangeable counters.

## Supported contract

The general resource uses `floatValue` and is shown as a diagnostic sensor.
Source-specific leaves support the WDDW2 `floatValue` scalar as well as the
ConnectKey `emonValue` format with the known parts `total`, `ch`, `cooling`,
`dhw` and `pool`; the two formats are checked separately. Multipart values
may come as an object or as an array of objects. The parts may also come as a
list of up to eight objects in `value`, as a TC100.2 reports them (for example
one object with `total`, `ch` and `dhw`); a longer or empty list, or a list
with something other than objects, stays `invalid_structure`. Only known parts
become entities. Empty or partial supported responses retain stable part
entities. The mapping and validation of the WDDW2 types are documented in
[WDDW2 types](wddw2-types.md).

The integration accepts numeric, finite, non-negative whole counts with no unit
or the dimensionless `other` unit. Integer and whole floating-point
representations produce the same integer. Strings and booleans are rejected.
The integration does not round (apart from the rounding error described below),
truncate, sum parts, fill missing values with zero or substitute another
source. Counts above `2**53 - 1` are rejected to avoid lossy downstream numeric
storage; this is an integration precision limit, not an appliance-specific
maximum.

Surrounding whitespace in counter units is ignored before they are checked. A
single space, tabs and non-breaking spaces count as an empty unit; surrounding
whitespace around `other` is accepted too. Actual units such as `C` and
`kWh`, and unexpected text are rejected. This rule applies to both the general
counter and the supported `emonValue` counters of individual heat sources. It
does not change unit handling for other sensors.

A word for a plain count counts as an empty unit as well, in any letter case:
`other`, `count`, `starts`, `1`, `x` and `pcs`. A whole count may also
come as `integerValue`. A value less than one millionth away from a whole
number is that whole number (a count written with a rounding error); any other
fraction stays `not_integer`. A unit field that is no text counts as not
reported (see
[validity of readings](reading-validity.md#reported-forms-read-tolerantly)).
Tested with constructed answers; not yet confirmed on a real gateway.

The optional `state` array contributes numeric error markers only for
`short`, `open`, `overflow`, `underflow` and `invalid`. A matching marker
makes the reading unknown. Missing, null or empty optional metadata is allowed.
A `state` that is no list makes counter readings unknown. A long list does
not: of a list with more than 256 entries the first 256 count, and a single
unreadable entry (one that is no object, or a marker that holds no number) is
left out and the markers of the other entries still count; a marker given as a
text that holds a number (`"-3276.8"`) marks that number. Unknown fields,
including non-error state labels, do not become blanket numeric exclusions. A
declared `off: 0` therefore does not discard zero, and a legitimate `32767.0`
stays a count. Only the bounded numeric markers are retained, not arbitrary
state content.

Each response replaces its predecessor's metadata. A valid response without
an old marker can recover the reading. Conflicting values for the same known
part make that part unknown; other valid parts remain usable. Identical valid
duplicates are accepted. An unassignable malformed multipart item makes that
response's part readings unknown.

## Identity, availability and statistics

The general counter has the identity `gateway:heatSources:numberOfStarts`,
the parts of a source have `gateway:heatSources:hsN:numberOfStarts:part`, and
the scalar of a source has `gateway:heatSources:hsN:numberOfStarts`. The
scalar never reuses the multipart total's identity or statistics. Registry
recovery retains both identities if a device has reported both formats; only
the currently matching format can produce a value. Each supported source is
created on its own and enabled by default when first created; losing one source
never creates an additional general entity. A part that does not occur in the
reading the entity is created from (for example `cooling` on a gas boiler) is
created disabled, like `pool`; the key decides, not its value. Without a
usable reading (empty, or a form that is not read), the parts keep these
defaults. The general counter `/heatSources/numberOfStarts` is created
disabled when the system reports exactly one heat source: it then counts the
same starts as that source's `total`. Existing registry choices, including
disabled entities, remain unchanged, also when discovery misses a counter for
a while. Equal values do not establish equal meaning. A source number does not
by itself identify a boiler or heat pump.

A successful response with an unusable reading produces `unknown`. A failed
read produces `unavailable`. Neither condition publishes a synthetic zero.
The last successful payload may remain in memory for recovery bookkeeping,
but an unavailable counter does not return that payload as a current reading.

The state class is `TOTAL_INCREASING`. A lower valid raw count is passed
through unchanged, so Home Assistant applies its normal reset semantics. The
integration creates no offsets and does not rewrite existing statistics. A
lower reading alone cannot establish whether an appliance actually reset its
counter. For example, counts 100, 105 and 110 give a sum of 10, even with a
declared error marker and an unavailable reading in between; a following count
of 3 gives a sum of 13 through Home Assistant's reset handling.

## Recovery and request cost

Exact supported identities are restored only within their config entry and
gateway. Restored paths join the existing bounded discovery roots. A registry
entry supplies entity shape, never a fresh reading. Only actual successful
responses supply current schema and count data.

Accepted source IDs retain their exact spelling, including dots and non-ASCII
characters; creation and recovery check them the same way. Traversal segments,
empty IDs, query or fragment components and ambiguous entity identities are
rejected.

Registered leaves and explicitly referenced leaves that discovery attempted
remain eligible for recovery. Failed optional probes and references not
attempted because of discovery limits are not promoted. All recovery paths
share the 512-distinct-path budget. The eight-level discovery limit and the
maximum of 30 paths per bulk request apply.

Recovery uses the slow group: 15 minutes with the standard profile and
30 minutes with the cloud-friendly profile. A confirmed or registered counter
can recover after a 404 on its next due group read. A newly advertised counter
that has never succeeded keeps the 24-hour not-found pause. Forbidden responses
and service failures follow the normal pauses and backoff of the polling. A
first forbidden response without any successful snapshot uses the 24-hour
pause; a previously successful resource uses the threshold for repeated
forbidden responses, while other due resources are still read. Recovery creates
no retry timer of its own.

The request increase is bounded by the additional admitted paths. One recovered
path adds one item per due group read; it adds a bulk HTTP request only when
another batch is needed. The normal transport retries apply. For example, 65
due paths go out as bulk requests of 30, 30 and 5 items, and successful poll
cycles make no individual GET requests.

## Diagnostics and validation

Diagnostics contain `start_counter` in the relevant capability entries and
`start_counter_recovery` per gateway. These sections describe schema support,
reading rejection reasons, marker count, pending reads and resource-limit
status. They do not export counts, raw marker values or unknown field text.
Capability assessment describes the current resource, not the user's actual
entity-registry settings.

CHLINDE confirmed on a Buderus G125 BE ECO-21 that the counter with a
single-space unit shows its value. Every recovery scenario and systems with
several heat sources are covered only by tests with synthetic answers, not yet
by physical installations.

Thank you, CHLINDE, for the initial implementation in PR #72 and for the unit
correction, its regression tests and the appliance test in
[PR #75](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/pull/75).
