# Privacy and fixture policy

PointT data can reveal identity, location, network configuration, equipment,
household routines, and energy use. Redaction is a product feature and a test
requirement.

## Never commit or publish

- access/refresh tokens, keys of the Open Web API, OAuth codes, redirect URLs,
  account subjects, or email;
- gateway IDs, UUIDs, serial numbers, MAC addresses, SSIDs, or IP addresses;
- location/time-zone data and user-defined circuit or schedule names;
- complete unreviewed response bodies or detailed usage profiles;
- proprietary app files, certificates, client secrets, or vendor logos.

## Contract fixture requirements

Fixtures contain the smallest structural evidence needed for a behavior. Stable
identifiers use fixture-local replacements such as `gateway-a`; free text and
base64-like names are removed; values are removed or coarsened unless their
exact boundary behavior is the subject of the test. A fixture documents device
class, firmware family, capture date, redaction method, and evidenced feature.

Automated redaction tests must reject token-shaped values, email addresses,
network identifiers, and known source IDs. Raw captures belong outside the
repository in an explicitly sensitive local directory and are never collected
automatically by Home Assistant.

Locally displayed identity diagnostics do not relax this policy. Serial
numbers, UUIDs, country data, and sanitized system information are disabled by
default in Home Assistant and must never be copied into issues, fixtures, logs,
or diagnostic exports without explicit redaction. The `Tok` field of system
information is the place number of a component, not a secret; it
appears with the type number in the diagnostics block `plant` and in the
attribute `components` of the heat generator sensor. The plant model only
compares the serial number fields of system information (`No`,
`ProductSerialNumber`, `ModuleSerialNumber`) and `ProductUuid` with the
other fields of a row, to leave out a text equal to them; it never keeps or
shows them. The gateway's own device shows its serial number as before.

## Open Web API specification and key

The contract files of the Open Web API
(`tests/fixtures/contracts/open-web-api/*.yaml`) and the facts the
integration extracts from them
(`custom_components/bosch_buderus_heating/open_web_api/_spec_*.py`) come
from the specifications of the manufacturer, published under the Apache
License 2.0. The notice of origin and the license lie next to the files:
`custom_components/bosch_buderus_heating/open_web_api/NOTICE` (with
`LICENSE`), `tests/fixtures/contracts/open-web-api/NOTICE` and
`scripts/api_spec/NOTICE`. The extracts keep paths, schema constraints,
write limits and rate rules and drop descriptions and examples;
`scripts/api_spec/` holds unchanged copies as the input of the catalog
generator and is not part of the release archive. No text or picture of the
developer portal is part of the repository.

The key of the Open Web API is never part of a fixture, a log or a
diagnostics export. Test data of the Open Web API use synthetic gateway IDs
(such as `100000001`); `capture-2026-12-25.json` is synthetic test data in
the shape of the answers of a real gateway, with constructed values,
identifiers and times.

## Stored plant row

The file `.storage/bosch_buderus_heating.calculated_values` keeps the saved
calculated values of all gateways, one row per key; each key starts with the
gateway ID, so the rows of a gateway are deleted with it (when no entry uses
the gateway any more). The file is private to the Home Assistant host and is
not part of any diagnostics export. The same holds for
`.storage/bosch_buderus_heating.published_counters` (the last number shown
by each energy counter entity, keyed by its unique ID, which starts with the
gateway ID): since 0.9.3-beta.8 its rows of a gateway are deleted with it as
well.

Since schema 49 of the diagnostics, one row per gateway (`<gateway>:plant`)
holds the plant model: the component lists of the cloud and of the local
access (place, type number, version, product name, hardware type, update
type, software identifier and article number of the model per component),
when each component was first seen and, for 30 days, when it disappeared,
the reported type values as safe tokens, the gateway class and firmware, the
inputs of the hybrid manager rule, the plant kind with its evidence and
conflicts, and the results of targeted reads. It never holds serial numbers,
UUIDs or the `No` field. The row is written only when its content changes;
it holds no running time stamps. After a restart it gives the plant kind
before the module list is read again. Versions of the plant model appear
here and in the diagnostics only, never in the attributes of the heat
generator sensor or in the log (the diagnostic sensor Outdoor unit software
version shows the version of the outdoor unit since 0.9.2); with the optional
component devices on, a device also shows the software version its
component reports, as the component list keeps it (a text with a control
character, longer than 64 characters or equal to an identifier of its row
is never kept). The form is
[`schemas/plant-store-row.v1.json`](schemas/plant-store-row.v1.json).

The test cases of the plant model in `tests/fixtures/plant_cases/` are
constructed from the structure of diagnostics files: type numbers and places
as reported, versions, names and article numbers constructed, identifiers
replaced by markers. A test checks that no marker reaches the diagnostics,
the stored row, the anonymized inventory or the log.

## Home Assistant diagnostics

The integration diagnostic export contains schema, aggregate state and a narrow
allowlist of technical metadata in schema 14. Known product labels, recognized
manufacturers, version strings made of letters, digits and `._-` (for
example a firmware version or the software version of a system component)
and validated installed circuit counts may be included. Its privacy declaration explicitly identifies
these allowed resource values when present. It omits config-entry data,
credentials, stable identifiers, unrestricted firmware/product text, current
measurements and settings, user-defined names, request URLs and response bodies.
Canonical logical IDs such as `hc2`, `dhw1`, and `hs1` remain visible in local
diagnostics so multi-circuit discovery can be investigated. Arbitrary device IDs
and unrecognized dynamic IDs are replaced with path placeholders. Unknown model
strings are reduced to a generic device class.

Request metrics are in-memory counters. They retain categories, status
classes, batch sizes, outcomes, and durations, but never a URL, gateway ID,
resource path, payload, or returned value. The counters reset on restart and
do not create cloud requests. See [diagnostics.md](diagnostics.md) for the complete
field and user-review policy.

RRC schema 20 adds availability and schedule-shape decisions. It excludes
switch times, temperatures, program contents and unknown field names.
Canonical RRC IDs such as `zn2` and `pg3` remain visible; other dynamic
identifiers are redacted. The contract fixtures and browser data are synthetic,
except an anonymized TC100.2 read structure with constructed values.
See [RRC zones and schedules](rrc-zones-and-schedules.md) for their scope.
The room controller functions of 0.9.0-alpha.5 have one synthetic fixture
each in `tests/fixtures/contracts/rrc/` (`zone_climate.json`, `absence.json`,
`dhw.json`, `circuit.json`, `system.json`, `energy.json`,
`device_settings.json`), built from constructed values in the shapes of the
TC100.2 diagnostics, never from copied answers. Event names in `absence.json`
are marker values, and a test checks that no marker reaches a log or the
diagnostics. The `rrc_features` diagnostics count these functions without
values, names, dates or device numbers.

The energy history statistics and their stored import state are named by a
token of the gateway instead of its ID: an HMAC-SHA256 of the gateway ID,
keyed with the Home Assistant instance ID and cut to 16 hex digits (12 in the
statistic ID). A plain hash could be found back by hashing candidate IDs; the
keyed token cannot without the instance ID. Neither the gateway ID nor the
instance ID nor the token appears in the diagnostics.

Some resources are never requested at all, on any gateway: the radio device
arrays `/devices/devN` of room controllers (they carry the radio key `dlk` and
the radio identifier `sgtin`), `/devices/productLookup`, every `homematicip`
subtree, `/gateway/userPassword`, `/gateway/user/*`, `/gateway/installer/*`,
`/gateway/test` and everything below it,
`/system/location/*` and `/system/autoAway/users/*` (the list and the
user entries, whose `name` holds a first name), except each user's away
status `/system/autoAway/users/usN/awayStatus`: it is read for the binary
sensor *User N absent* (disabled by default, named by the number only),
never becomes another entity, and a stored inventory keeps only its
description, not its value. The other resources are not stored in
the discovery inventory either; an inventory of an earlier release drops them
when it is loaded. `dlk` counts as an identifier word like `sgtin`. The
synthetic fixture `ct200-shapes.json` fills these resources with marker
values, and a test checks that no marker reaches a request, the stored
inventory, a log, an entity state or the diagnostics.

Maintainers can reduce a downloaded diagnostics report further with the
[anonymized inventory exporter](anonymized-inventory.md). It removes runtime
metrics, discovery details, all technical values, concrete diagnostic paths,
and display names. It permits only structural capability fields and rejects reports that do not
declare all privacy guarantees or contain concrete heating-circuit, hot-water,
or heat-source IDs in their exported capability templates.
