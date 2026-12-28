# ADR 0007: Read plan with a request quota

- Status: Accepted
- Date: 2026-12-26

## Context

The Open Web API grants each gateway a request quota `q` per 24 hours and
reports it in its answers; the app cloud has no such quota. A coordinator
that polls a gateway of the Open Web API has to plan its requests so that the
readings stay current and the quota still leaves room for writes, explicit
refreshes, probes and the discovery. The plan has to follow from values the
integration knows when the coordinator is built, not from guesses about the
size of a plant.

## Decision

Each kind of access has a read plan (`read_plan.py`, no Home Assistant
imports). The plan of the app cloud has no quota share and runs as written.
The plans of the Open Web API carry these values:

- `quota_share`: the share of `q` the own requests of a day may use:
  0.6 without local readings (O) and 0.25 with a local access of the plant
  (OL).
- `quota_reserve`: the share of `q` kept free beyond the timed readings and
  the recordings, for the start readings, the probes and the fault candidates
  (plan 3.9): 0.045 (O) and 0.045 (OL); for O as measured by the budget runs
  of a plant at the limit (0.005 left a day at up to 654 requests, above
  0.6 q). An explicit refresh takes the place of a cycle: it reads only
  the groups the plan did not read within the spacing of the gate (main
  interval less half a wake-up), so no path is read twice within it; with a
  refresh every minute the slow groups are read once per main interval
  instead of their own interval, and the day stays within 0.6 q; writes
  have a budget of their own. With `q = 1000`
  and at most 30 recording requests a day the timed readings may use 525
  requests a day (O) and 175 (OL). OL counts the 30 recording requests as
  well, although with a local access the recordings do not go through the
  Open Web API: the conservative side.
- `event_spacing`: only in OL. After a change of the active fault codes the
  settings are read in the next wake-up, at most once per 10 minutes; a
  change within that time waits for its end.
- `unavailable_probe` (in the recovery policy): past the hold limit of a
  failed main cycle one read of `/system/basicInfo` replaces each main cycle
  until it answers; the groups keep their pace. Its first answer ends the
  state and the cycle goes on as planned.

The target of the timed readings is `(quota_share - quota_reserve) * q` less
the recording requests of a day (`polling_target`). `apply_read_plan`
computes the intervals once, when the coordinator is built, from `q` and the
number of paths per poll group (the stored paths the access offers; in OL
without the paired readings the cloud does not read while their local value
is valid: those the local access gives by its inventory, that cannot be
adjusted through the cloud and that no control or calculation reads from the
cloud; while the local access has published no inventory every paired
reading counts):

1. Above the target the classes are stretched in steps of five minutes: the
   hourly containers first, then the slow readings, then the main readings,
   each to at most four times its interval in the table.
2. Once a later class was stretched, the earlier classes are shortened again
   in the reverse order while the target still holds.
3. The values that follow the main interval (validity, hold, outage log,
   fault list, protection pause) follow the stretched main interval.
4. A plan that stays above its target at the longest intervals runs with
   them; the request gate holds the budget.

A new plan is computed only by a new start of the source of the binding (its
new coordinator computes the plan): after the first complete discovery when
the paths per group or the circuits differ from those the plan was built
with, when `q` of the gateway has differed from the plan's `q` for 24 hours,
when the paired readings the local access gives by its inventory have
differed from the plan's for 24 hours (a local outage keeps the inventory and
starts nothing), and when the plant changes between O and OL. A running coordinator never
changes its plan.

## Consequences

- The plan is a pure function of the table, the paths per group and `q`;
  it can be checked without Home Assistant and without a network.
- The admission table of the request gate stays the only rule for what a
  request may do at each budget level; the read plan only decides what the
  coordinator asks for.
- A change of `q` or of the paths reaches the plan with a delay (24 hours,
  or the first complete discovery); until then the gate protects the quota.
- The app cloud is not affected: its plan has no quota share, no reserve, no
  event spacing and no unavailable probe.
