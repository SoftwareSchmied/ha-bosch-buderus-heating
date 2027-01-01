# Diagnostics and request metrics

Home Assistant can generate a diagnostics report for Bosch/Buderus Home Comfort.
It is intended for troubleshooting and support and does not make additional
cloud requests.

Schema 57 adds `recovery` to each local access under
`connections[].local[]` (K40/MX400), the start after a pause (#186): `stage` (`probe` while the
single check read after a pause is due or runs, `ramp_up` while the next
reads still run one at a time, otherwise `normal`), `ramp_up_reads_left`,
`successes_in_row`, `pause_step` (the failures in a row that set the length
of the next pause; it goes back to 0 only after ten working reads in a row, at
least a minute after the check read), `ramp_ups` and `ramp_ups_interrupted`
(ramp-ups that a new pause cut short). Fixed codes and counts only;
`null` while the access does not run. The connection reuse of such an
access adds `fallbacks_ended_by_link_failure` and
`reuse_failures_with_link_failures` (see the read health below). Schema 57
also adds `gateways[].cooling_gateway_update` and, in the sign-in record,
`access_token_expiry_source`; both are described below.

Schema 56 adds to the read health of each local access under
`connections[].local[]` (K40/MX400) where a connection to the gateway
failed (#186): `failure_stages` counts the failed reads per stage since the
access started, and `recent_failures` keeps the last 10 of them. The stages
are `tcp_connect` (no TCP connection: no answer in time, refused or
unreachable), `tls_handshake` (TCP connected, the TLS handshake failed or got
no answer in time), `certificate` (the handshake completed with another
certificate than the confirmed one), `request_timeout` (the request was sent,
or the connection was ready for it, and no answer came in time) and
`response` (the answer began but broke off). Each case holds `at` (UTC),
`stage`, `failure` (the fixed failure code, for example `request_timeout` or
`connection_failed`), `connection` (`new`, `reused` or `null` before a
connection), `inspection` (whether it happened during the separate
certificate inspection) and `after_ms` (the time since the read began). The
stage comes from what the read itself had reached; no further request,
connection or packet is sent for it. Codes and times only, no address, path
or value. From this schema on, `pauses_total` counts a pause of the access
once until the gateway answers a read again, not once per pause step; a step
that follows a failed probe read shows in `recent_failures` and in the debug
log. While the single read after a pause is due or runs, the access still
reports `paused` although the pause itself has ended: its remaining
`gateway_pause_seconds` is then 0.

Schema 56 also adds `direct_probe` inside `cloud_signals` (#155): when the
cloud refuses the signal list of a K30/K40 family gateway (HTTP 403, 404 or
405), it shows the direct reads of up to 8 known signals (supply setpoint,
requested supply temperature, room setpoint and eco prevention state of each
heating circuit): per signal its `path` and the gateway's answer, and with an
answer its `type`, `unit` and `value`. The details are described with
`cloud_signals` below. No entity is created from it; iCom gateways and
gateways whose local access reads the signals itself send no such request.

Schema 55 adds `read_load` to each local access under
`connections[].local[]` (K40/MX400): `brake_active` and, for each read
track (`signals` and `data_points`, see [local polling](local-polling.md)),
`percent` (the load, the same figure as the sensors *Local access – … load*,
see [entities](entities.md#local-access-load-of-the-read-tracks)),
`needed_starts_per_minute`, `start_gap_ms`, `average_response_ms` (the
average gateway time), `average_read_ms` (the average end-to-end time) and
`borrowable_seconds` (the seconds a minute the track may borrow from the
signal track, which its load counts; always 0 for the signal track);
`null` while the local access is not running. `start_spacing` reports the
spacing per track under `tracks` (below), and the read health of a local
access adds `gateway_wait_by_track` and `signal_list_gateway_wait` (the
gateway time of the signal list `/signals` on its own). Numbers only, no path
or value.
Each such local access also reports `fast_reads` (see
[fast reads](local-polling.md#fast-reads-10-s)): `enabled`, the chosen `paths` (empty while fast reads are off),
the paths read every 10 seconds now (`active`), chosen paths that are not
(`ignored`, with a fixed reason: `not_eligible`, `no_entity`, `disabled`,
`not_shown` or `unconfirmed`), `suspended`, `suspend_reason` (`brake`,
`pause`, `hold` or `load`), `extra_reads_per_minute` and `stored_ignored`
(what of a stored choice this version could not use: `not_an_object`,
`unknown_keys`, `invalid_enabled`, `invalid_paths`, `invalid_path`,
`duplicate_paths` or `too_many_paths`; empty normally); `null` while the local access is not
running. Each entry under `resources` adds `fast` and
`read_interval_seconds` (how often the path is read now; its freshness keeps
`target_interval_seconds`). These are resource paths, never values.
Each such local access also reports `radio_rotation` (see
[radio devices in turn](local-polling.md#radio-devices-in-turn)): `devices`,
`devices_per_minute` and `round_seconds`; counts only, `null` while the
local access is not running.

Schema 54 counts a local answer that is the marker of a sensor that is not
there as `sensor_missing` in `cloud_reasons` (before `local_invalid`; see
[source selection](source-selection.md)). It adds `entry_structure` to the
resource of `/heatSources/{hs}/info` and `/heatSources/delayTimer` and to
their paths in `tree_inventory`: the number of entries, the number per kind
(`object`, `string`, ...), the field names of the entries (plain words with
at most two digits, at most 32) and how many other field names there are,
never a value. And it adds `entry_setups`: how often the entry was set up
since Home Assistant started, and the last five setups, each with its time
(UTC) and a fixed reason: `start` (the first setup while Home Assistant
starts), `entity_change` (an entity of the entry was enabled; Home Assistant
reloads the entry about 30 seconds later), `options` (the settings of the
entry were changed), `reauth` (the cloud sign-in was renewed) or `unknown`
(any other reload, for example one started in the user interface). A short
outage of every entity at the time of a setup is that reload.

Schema 53 adds `write_traces` to each gateway, to each entry of
`wallboxes[]` and `pointt_air_conditioners[]` and to the `bacon` block of
the additional cloud: a trace of the last changes since the start of Home
Assistant, with the requests each sent, the answers and the read-backs (see
[write traces](#write-traces)); masked paths and fixed codes only, never a
value. An entry under `connections[]` adds
`unknown_access` for a local access of a kind this version does not know (set
up by a later version, see
[configuration storage](configuration-storage.md)): the name of its marker,
such as `later_access`, never a value of it. Its `phase` is `unsupported`
while it is switched on and serves a system; switched off it is
`disabled`, without a system `idle`, as for any access.
Each gateway except a room controller adds `circuit_temporary_lookup`: the
lookups of a heating circuit's temporary setpoint after a change to automatic
mode, one read each (`series_started`, `setpoints_found`,
`series_refused_by_budget`: a lookup the budget holds back counts once per
change of the mode, not once per poll that asks again); see
[heating controls](heating-controls.md#temporary-setpoint-in-automatic-mode).
Each entry of `views_without_cloud[]` adds
`entities_without_value` (which entities show no value and why, see the
description of schema 41 below), each capability of an iCom gateway read in
full through its local access adds `display` and `device_code` (see
[capabilities](#capability-display-codes)), and `local_supplements` of an iCom
access adds `device_code`.
A plant recording read locally adds `local_invalid_share` when more than half
of the values of its last answer were invalid (see
[plant recordings](recordings.md)).
`discovery_recovery` adds `known_missing` (missing parts an earlier start
read), `restarts` (how often the gateway answered again after an outage and
the search started again) and `controls_in_notice` (the controls the repair
notice of missing controls names); its `state` can be `hourly` (parts known
before searched every hour after the schedule; in some earlier reports of
schema 53 `daily`, once a day) and its `last_result`
`expired` (not read within the 30 days of the inventory, no longer
searched). `runtime` adds `answer_waves`: the requests answered by a wave of
406 (`not_acceptable`) or, new, of 404 (`not_found`), whose readings kept
their last good values; their readings show the category
`no_answer_notfoundwave` and the result `not_found_wave`. Counts only.
The local access of an iCom gateway adds `tree_inventory`, a daily survey of
the gateway's tree (see [iCom local access](#icom-local-access)): per path the
result, type, unit and whether it is writable, never a value. In the paths of
the discovery, an unknown name below a root that mixes circuits with fixed
names (`/heatSources`, `/heatingCircuits`, `/dhwCircuits`, `/solarCircuits`,
`/swCircuits`, `/zones`, `/ventilation`, `/programs`) is now shown; only a
name that looks like an identifier (five or more digits in a row, a
hexadecimal run of eight or more characters, an address, or other characters
than letters, digits, `_` and `.`) is still masked as `{hs}`, `{hc}` and so
on. Names with a few digits such as `hc1`, `TB0` or `input2` stay visible.
The logs keep masking every unknown name. A device's own diagnostics start
with a `note` that points to the diagnostics of the entry (see
[Diagnostics of one device](#diagnostics-of-one-device)).

Schema 52 adds `system_update_logs` for a gateway whose software
update report was read: its last log lines, reduced by an allowlist (described
below). The paths of the auxiliary heater power
(`/heatSources/eHeater/powerElecActual`) and the fallback operation
(`/heatSources/fallbackOperation/status`) keep their names instead of showing
as `/heatSources/{hs}/...`; other names below `/heatSources` stay hidden
(until schema 53, see above).

Schema 51 adds further fields, again only counts, flags and
fixed codes, never readings, names, addresses or identifiers:

- cloud access: `leaf_probe` in `cloud_data_access[]` of an iCom gateway
  whose discovery the cloud refuses with 428 (see
  [cloud data access](#cloud-data-access)); in `connections[]`
  `bacon_pause` (additional cloud) and `auth_pause` (sign-in service) next
  to `cloud_pause` (see [cloud pauses](cloud-pauses.md));
- requests: the result category `malformed` in the call results and in
  `last_error_category`, the deferred reason `reused_connection_cut`, and
  in the gateway `runtime` `malformed_reading_pauses`,
  `fault_sources_waiting`, `fault_sources_retry_in_seconds`,
  `fault_source_reads_without_answer` and
  `fault_sources_counted_as_waiting` (see [faults](faults.md));
- faults: `resource_results` counts the results of several sources behind
  one masked path; a gateway whose report meets an answer of an unexpected
  shape appears only as `{"label": "gateway_<n>", "error": "unavailable"}`;
- holidays: `calendar_writes_available` matches what the calendar offers;
- iCom: `holiday_writes.last_write` (the last holiday change, see
  [iCom gateways](#icom-gateways)) and `address_search.reset_found`
  (gateways found whose private password was reset);
- performance factors: `today_start` can be `midnight_and_statistics`;
- room controllers: `hourly_resume_pending` in `energy_history`;
- wallboxes: `retrying` for single values and connection states;
- additional cloud: `withdrawn_commands`, `months_in_progress` in
  `bacon_history` and the reason `history_error`;
- privacy: removed parts of a text show as `[redacted]`, and `code` or
  `errorId` with a long number, a long hexadecimal run or a network address
  show as `other`.

Schema 50 adds further fields, again only counts, flags and
fixed codes, never readings, names, addresses or identifiers:

- faults: `history` and `below_user_display_level` (see [faults](faults.md));
  in `cloud_data_access[]` `precondition.status` (`428` or `423`) and
  `product_type_status` (`400` for a room controller the cloud does not
  support);
- requests: `request_metrics.timeouts_seconds`, the direct read reason
  `switch_program_list_404` and the module probe evidence `capped_at:6`;
- plant: the evidence `ventilation_values` and `inputs.ventilation_values`;
- room controllers: `ui_icons.unknown_icon_count`,
  `program_management_issue`, the new `energy_history` fields and the
  contract `hybrid_low_noise`; circuit names in `program_names` as tokens
  (`circuit_name_not_offered` outside K30/K40);
- tariffs and hybrid systems: `optimised_hours` and
  `gateway_update_required`;
- recordings: `answer_gap_with_value`, `answer_unit_assumed_kwh` and
  `unit_changed` (see [recordings](recordings.md));
- iCom: `local_writes` and `address_search` of the local access, a system
  without a cloud account under `gateways` with `local_tree` and
  `local_control`, and `can_parts` on a CAN bus;
- `support_status` (`expected_untested`) of K21 and K21RF gateways and
  `softener_log` per water softener;
- additional cloud: `region`, `device_list`, `region_changes`,
  `live_report.host`, `water_softeners` and `bacon_history`;
- wallboxes: `connection` and `chargelog_field_names` (see
  [wallboxes](pointt-wallboxes.md)).

Schema 49 adds `gateways[].plant` and the same block in
`views_without_cloud[]`: the plant model with the components of the module
list (type number, place, version, hardware type, product name, update type,
software identifier, article number of the model), the reported type values,
the plant kind with its evidence and conflicts, and the stored plant row
(see [plant model](#plant-model)). Serial numbers are never part of it. The
anonymized inventory keeps only `plant_kind` of it.

Schema 48 adds, again without readings, names or identifiers:

- `cloud_data_access`: for each gateway whose cloud data were refused or
  partly refused, how the cloud answered and what the gateway list reports
  about its passwords, as flags only. The schema number stays 48. See
  [Cloud data access](#cloud-data-access).
- `gateways[].calculated_values`: the calculated defrost detection of the
  gateway. `defrost_capable` says whether the gateway shows evidence of a
  heat pump that defrosts; `defrost` holds the state of the detection
  (`capable`, `active`, `running`, `settling`, the path and the origin
  `local` or `cloud` of the source in use, the number of defrosts counted
  and the start of the last one), `null` before the detection runs. See
  [calculated values](calculated-values.md).
- `gateways[].local_only_healed`: local-only entities given back at a start
  since Home Assistant started, as counts: `restored` (an entry an earlier
  version removed), `taken_back` (an entry an earlier version handed over to
  the cloud's sensor), `continued` (a cloud entity in use that continues as
  the local-only entity under its entity ID), `cloud_entries_removed` (cloud
  entries the integration had created disabled) and `cloud_entries_kept`
  (cloud entities in use left next to a registered local-only entity at the
  last start). See [entities](entities.md).
- `bacon` (additional cloud devices; per connection under `connections[].bacon`),
  new keys without identifiers or readings:
  `cloud_hold` (the limits `grace_cycles` 3 and `grace_max_seconds` 300,
  `holding`, `failed_cycles_in_a_row`, `holds_started`, `holds_expired` and
  `carried_over_expired`: how often the hold ran out with a device still carried
  over; it replaces the former `renewal_grace`, whose 90-second window of a planned
  token renewal is part of the same hold now),
  `live_report` (`reports_sent`; `errors` by class `4xx`, `5xx`, `network`,
  `paused`, `other`; `disabled_for_connection`, `disabled_total`;
  `last_report_age`) for the active-client report, and `availability` per device
  family (`midea_climate`, `dehumidifier_*`, `air_purifier_*`, `water_heater_*`,
  `other`): the counts `devices`, `online_true`, `online_false`,
  `online_unknown` and `available`, and per event (`last_sign_of_life`,
  `last_information`, `last_sensor_message`, `last_state_read_answer`) the number
  of devices per age class (`under_5_min`, `under_15_min`, `under_1_h`,
  `under_6_h`, `6_h_or_more`, `never`). The schema number stays 48. See
  [the connection foundation](bacon-connection.md).
  Schema 50 adds `region` (`eu` or `us`), `device_list` (`v2` or
  `v1_fallback`, the list that named it) and `region_changes`, and
  `water_softeners` with the counts `identified`, `metadata_current`,
  `sensor_current` and `unknown_phase` (see
  [water softeners](bacon-water-softeners.md)), and `bacon_history` per family
  (`rac`, `hpwh`, `dhw`) for the daily energy statistics: `devices`,
  `imported_days`, `imported_months`, `months_refused`, `invalid_records`,
  `days_behind`, `last_cycle_requests` and the categories `stopped`, `waiting`
  and `reasons`, never values, dates or names (see
  [air conditioners](bacon-air-conditioners.md)).
  Schema 51 adds `connections[].bacon_pause` (the pause of the additional
  cloud, apart from `cloud_pause` of the heating cloud) and
  `connections[].auth_pause` (the pause of the sign-in service; see
  [cloud pauses](cloud-pauses.md)), `withdrawn_commands` (unconfirmed commands whose open
  fields were taken back) and, in `bacon_history`, `months_in_progress`
  (devices whose month query goes on in a later cycle); `reasons` may name
  `history_error` for an error answer that is no schema error.
- `heat_source_type`, `heat_source_type_evidence` and `unnamed_modules` in
  `gateways[].heat_generator`: the heat source type (`air`, `brine` or
  `water`), the paths or signals it comes from (`reported_defrost` for a
  defrost the plant reported earlier), and the module
  rows without a product name counted by hardware type (see
  [heat generator modules](#heat-generator-modules)).
- `gateways[].recordings`: the reads of the plant's recordings and the
  optional statistics import, including `time_zone_on_the_hour`,
  `local_paths_read_by_days_only`, `cloud_paths_left_out`, the state
  `failed` per recording and, on a hybrid system, `heat_pump_source` with the
  heat pump's own recordings (`hs2_total_heat` …) (see
  [plant recordings](recordings.md#diagnostics)).
  The `events` of a recording count `answer_count_form`: slots of an answer
  whose count does not fit one value per hour, which are not taken (see
  [counts that do not fit](recordings.md#counts-that-do-not-fit)), and
  `months_corrected`: months of a recording kept as samples of the mean that
  an earlier version stored too high and that were corrected (see
  [samples of the mean](recordings.md#samples-of-the-mean-power)), and
  `import_rows_unknown`: imported rows after the last imported hour of the
  integration's record that the record did not know (Home Assistant ended
  without saving it), written again (see
  [import into the statistics](recordings.md#import-into-the-statistics)).
- `gateways[].performance`: the history behind the performance factors
  (see [calculated values](calculated-values.md#performance-factors)):
  `recordings_attached`, the number of counter entities found
  (`counter_entities`), the number of days and months per mode and quantity
  from the recordings (`days_recorded`, `months_recorded`) and from the
  counters' statistics (`days_counted`), the confirmed recorded days left
  out because the plant recorded them only partly
  (`days_recorded_incomplete`), how today's start was found
  (`today_start`: `midnight`, `statistics`, `midnight_and_statistics` (some
  modes from their last readings, the others from the statistic) or `null`;
  `today_modes`;
  `today_start_lookup` for the last search in the statistics), whether the
  history was read since the start (`history_read`) and the last refresh
  (`last_refresh`). `{"waiting": "not_started"}` before the first
  start.
- The discovery counters of containers read directly
  (`direct_probe_containers`, `direct_probe_paths`,
  `direct_probe_paths_discovered`, `direct_probe_paths_over_limit`,
  `direct_probes`), described under
  [missing controls](#missing-controls).
- `gateways[].activity_inputs_missing`: per heating
  circuit (`hc1`, `hc2` …) the inputs of the calculated activity that the
  plant does not offer, today `["pump"]` when the circuit has no pump value.
  Such a circuit has no **Activity (calculated)** sensor. Circuits with all
  inputs are not listed; the object is empty for a room-controller plant.
- `gateways[].zone_climates`, only for a zone controller: per zone
  (`zone1`, `zone2` …) its current `side` (`heating`, `cooling`, `null`
  while the season is unknown), whether the climate is `available`, whether
  the mode and the target can be changed (`mode_writable`,
  `target_writable`), whether a temporary setpoint exists and takes the
  clear value (`temporary_setpoint`, `temporary_clearable`), whether the
  zone has a heating circuit (`heating_circuit_assigned`), whether its
  calculated action is known (`hvac_action_known`) and a `rejection_reason`
  (`season_unknown`, `circuit_unknown_cooling`, `mode_invalid`, `mode_not_writable`,
  `control_type_read_only` or `null`). Each zone also has
  `writes`: the counts of the changes made through its climate and clear
  button (`writes_rejected`, `writes_sent`, `writes_confirmed`,
  `writes_unconfirmed`, `writes_failed`), the `last_step` (`kind` mode,
  target or clear, and its `result`) and `rejected_reasons` (fixed tokens
  only); no value, name or path. A mode with a temperature counts as two
  steps. `gateways[].zone_setpoint_recovery` (same condition) counts the
  series that look for the setpoint of a zone's new mode
  (`series_started`, `setpoints_found`, `series_refused_by_budget`, once
  per refused series, as for `circuit_temporary_lookup`). See
  [zone controls](zone-controls.md#zone-climate).
- `extra_probe_limit`, `extra_probes_requested` and `resource_limit_scope`
  in `gateways[].discovery`: the allowance outside the 512 shared paths for
  optional probes and direct reads (400 for the start-up discovery, 0
  otherwise), how much of it was used, and after a `resource_limit` whether
  the shared budget (`shared_budget`, only advertised references or catalog
  paths were left) or the allowance (`extra_allowance`) ended the
  discovery; `null` otherwise. See
  [request behavior](request-behavior.md#startup-order-and-time-budgets).
- `identical_device_refused` in `gateways[].discovery.paths_not_read` and as
  the `read_policy` of such a path: a leaf of a radio device that was not
  requested because the cloud refused the same leaf on a device listing
  exactly the same children (see
  [zone controls](zone-controls.md#discovery-on-large-zone-controllers)).
- `gateways[].circuit_controls`: `unknown_temperature_levels`, the number
  of heating circuit temperature levels with a name that is not operated
  (no names), `extra_settings`, per function (boost mode, duration and
  temperature, cooling operation mode, heating and cooling thresholds,
  setpoint optimization, open window detection, and since schema 53 the
  heating curve points, the room influence and the control type) four counts: `present`,
  `writable`, `with_options` and `with_limits` (no paths, no values; see
  [heating controls](heating-controls.md#boost-cooling-mode-and-further-circuit-settings)),
  `variable_tariff`, for the two tariff paths of an iCom
  gateway only their type, `missing` or `not_probed` (no values), and
  `optimised_hours` (iCom only, since schema 50), the last request for the
  optimised hours of the tariff: `outcome` (`ok`, `refused`,
  `sign_in_required`, `rate_limited`, `no_answer`, `server_error`,
  `unexpected_status`, `unexpected_form` or `error`), `status` (the HTTP
  status, if any), `hours` (the number of hours in the last answer) and
  `attempts`; never prices, tariff names or the tariff number (see
  [heating controls](heating-controls.md#variable-electricity-tariff)),
  and `setpoint_transitions` (not on iCom gateways, since schema 53), the room
  setpoints of 0 °C in automatic mode since the start: `zero_runs` (runs of
  such readings), `held` (runs shown with the last value), `ended_within_hold`
  (held runs that ended with a new value), `shown_off` (runs shown as "off")
  and `hold_seconds`; counts only (see
  [heating controls](heating-controls.md#a-setpoint-of-0-c-at-a-switch-point)).
- `gateways[].system_controls`: per function (silent mode power reduction,
  start time and stop time, low-noise mode and duration, pool target of the
  heat source and pool mode) four counts: `present`, `writable`,
  `with_options` and `with_limits` (no paths, no values; see
  [heating controls](heating-controls.md#silent-mode-low-noise-operation-and-pool)).
- `gateways[].cooling_gateway_update`: `update_required` and `circuits`
  (the heating circuits such as `hc1` whose cooling control type answered
  404 while their cooling mode answered 500 in the discovery: the gateway
  firmware is too old for their cooling). Then a repair notice asks for a
  gateway update; nothing is written and no update is started. A 404 of the
  control type alone stays silent.
- In `gateways[].switch_program_writes`: per program also `kind`
  (`heating`, `dhw`, `cooling`, `zone`, `ventilation`, `wddw2`),
  `value_type` (`level`, `absolute` or `degrees`), `notes` (form tokens
  such as `program_limits_missing`, `program_range_missing`,
  `program_step_missing`, `setpoint_property_missing`, `program_empty`;
  `program_range_default` and `program_step_default` when a heating program
  without a reported range or step uses 5 to 30 °C in steps of 0.5; tokens
  such as `unknown_fields` or `program_over_limit` for a program that is
  shown but cannot be changed, see
  [heating controls](heating-controls.md)) and
  `point_shapes` (`reviewed` for the known `{dayOfWeek, setpoint, time}`
  form, otherwise its key names and value types, never values); further
  `edit_issue` tokens (`program_limits_missing`, `levels_unknown`,
  `program_range_missing`, `program_step_missing`, `number_format_unknown`,
  `point_out_of_range`, `program_mode_not_absolute`, `mixed_setpoints`, and
  for WDDW2 `unit_switched_off`, `not_schedule_mode`, `time_zone_undefined`); the
  counters `cooling`, `zone`, `ventilation` and `wddw2` like `heating`; and
  `program_names` with, per name path, `editable` and `issue`
  (`name_no_value_config`, `name_coding_unknown`, `name_max_length_zero`,
  `name_not_decodable`, `name_write_unproven_icom`, `not_writable`). See
  [heating controls](heating-controls.md#further-program-kinds).
- In `wallboxes[]`: `write_support` is now `true`; `values` lists the
  wallbox's single values by their fixed cp0 path (`known`, `writeable`,
  `refused` with `http_<status>` or `invalid_payload`, `polled` while an
  enabled entity shows them); `firmware_known` says whether a software
  version could be read; `write_counts` counts the outcomes of commands and
  settings (`start_confirmed`, `limit_unchanged`, `boost_not_confirmed`,
  `locked_refused`, …), never values, labels, names, brands or prices. See
  [wallboxes](pointt-wallboxes.md). New, schema number unchanged:
  `sections.<telemetry|conf|info>.unknown_field_names` lists the names (never
  the values) of keys in the answer that no parser reads, as plain tokens
  (letters, digits, underscore; at most 64 per section, sorted),
  `unnamed_field_count` counts keys that were not listed (other characters or
  beyond the limit); and `history` describes the opt-in history
  (`enabled`, the number of `requests` since start, `interval_seconds`, and per
  part `chargelog` and `energyhistory` whether it is `fresh`, its `error`
  category and whether it `has_data`), without dates or values.
- `pointt_air_conditioners`: one entry per air conditioner on a PointT
  gateway (device type `rac`) with the detected family, the detection
  state, freshness, readable, missing and writable paths, the offered
  controls, the number of listed functions, whether the active program was
  read, the count of sent and refused changes, and for the weekly programs
  `programs_read`, `program_edit_issues` (tokens such as
  `program_configuration_missing` or `editable`, no program IDs) and
  `program_writes` (see [air conditioners on a PointT gateway](pointt-air-conditioners.md#diagnostics)).

The anonymized inventory keeps dropping all of these sections.

Schema 47 adds `gateways[].heat_generator` and the same block in
`views_without_cloud[]`: the heat generator modules of the module list with
their product names and hardware types, never serial numbers (see
[heat generator modules](#heat-generator-modules)). It also adds a second
section, which holds no values, paths, names or identifiers:

- `hybrid_volume_flow`: one entry per system with cloud or local readings.
  `hybrid_detected` is `true` when the readings show a hybrid system;
  `evidence` lists why, as fixed codes: `hybrid_manager_signals` (signals of
  a hybrid manager), `hybrid_resources` (resources of the hybrid control),
  `system_type` or `heat_source_type` (the reported type names a hybrid
  system; the system type `eHybrid`, a heat pump with an additional heater,
  does not), and since schema 49 `hybrid_manager_component` and
  `heat_source_types_combined` from the plant kind (see
  [plant model](#plant-model)). A boiler type of the first heat source
  (`hs1` or `/heatSources/type`) with the outdoor status
  `NOT_CONNECTED` of the hybrid control is never a hybrid system:
  `hybrid_detected` is then `false` while `evidence` still lists what is
  present. Product names and other readings are never
  used.
  `volume_flow_readings` counts the volume flow readings of the system.
  `volume_flow` is `unverified` on a hybrid system and `as_reported`
  otherwise: volume flows are always shown as reported and never rescaled;
  on a hybrid system that is not yet confirmed against the device's own
  display.

Schema 47 also adds `local_setup_attempts`: the last 10 attempts to set up
or change a local access of this entry, oldest first, kept across restarts
and deleted with the entry. Each attempt has only `at` (UTC, ISO 8601, to
the second), `step` (the dialog step, for example `local_auth`), `result`
(`failed` or `succeeded`) and `error` (the code the dialog showed, for
example `local_invalid_credentials`, `local_unlock_required`,
`local_token_database_full` or `local_invalid_address`; the iCom dialog notes
its step `icom_access` with codes such as `icom_invalid_auth` or
`icom_no_private_password`, the latter when the gateway has no private
password stored, and
`unexpected:<type>` with only the type of an unexpected error; `null` on
success). A failed attempt can also have `detail`: `http_<status>` when the
gateway answered with an error status, or `not_sent` when the input check
stopped it before any request. When the comparison of the cloud's and the
local system information refused (`local_identity_conflict` or
`local_identity_incomparable`), `detail` names which part refused, as a fixed code (see the comparison reasons below). Login, password,
token, address, certificate data, serial numbers and gateway identifiers are
never part of it. Each failed attempt is also logged once at the info level
with only its step, its code and this detail.

`cloud_sign_in_attempts` is a separate list in the same form for the cloud
sign-ins of this entry: a new cloud access in the setup, adding one under
**Configure → Connections** and signing in again. It also keeps the last
10 attempts. `step` is `link_created`, `redirect_submitted`,
`code_exchanged`, `access_checked` or `success`; `error` is the code the
dialog showed, for example `invalid_redirect`, `state_mismatch`,
`auth_expired`, `invalid_auth`, `cannot_connect`, `rate_limited`,
`reauth_wrong_account` or `unexpected:<type>`. A dialog that showed a
sign-in link and was closed, or got a new link, before an address from it
was pasted gives `link_created` with `abandoned_after_link`; a dialog closed
after the sign-in but before its end gives `abandoned_after_sign_in`. A
sign-in that never reaches the redirect, for example because the sign-in
page shows an error, can only appear as `abandoned_after_link`. The
attempts of a first setup are kept only when that setup creates its entry.
The link, its state and code verifier, the authorization code, tokens,
e-mail addresses and account or gateway identifiers are never part of it.

A refused
comparison of a plant set up locally with the cloud it joins
(`cloud_local_first_conflict`, or `cloud_local_first_incomparable` when the
two sides could not be compared) has its reason in `detail` (#169; the
schema number stays the same): in the dialog that adds the cloud access on
each `access_checked` it leads to, and when the plant is selected on an
existing cloud access as an attempt of its own with the step
`connection_discover`.
The comparison reasons, in both lists:

- contradictions (the message says that the two sides do not describe the
  same system): `gateway_id_differs`, `gateway_serial_differs` and
  `gateway_hardware_differs` (the gateway's own module row),
  `module_serials_differ` and `module_hardware_differs` (only contradicting
  module rows, none matching);
- not comparable (the message asks to try again later and, if it stays, to
  attach the diagnostics of the entry to an issue):
  `cloud_gateway_incomplete` and `cloud_gateway_ids_inconsistent` (the
  cloud's gateway object), `cloud_info_invalid`, `cloud_info_incomplete`
  (the cloud's `/system/info` not completed yet), `local_info_incomplete`,
  `cloud_modules_missing`, `local_modules_missing` and
  `no_comparable_module` (no module with a serial number and hardware type
  on both sides; a serial number given as a number beyond 2^53 or with a
  fraction is left out on both sides, because it may be a rounded double).

When the local access of an iCom system cannot be used for this comparison
(`cloud_local_first_local_unavailable`, or `cloud_local_first_local_busy`
when waiting a moment and trying again helps), `detail` names why, in the
same places (#179; the schema number stays the same): `local_access_off`
(switched off), `local_access_stopped` (not running),
`local_access_unconfirmed` (its gateway not recognised),
`local_access_not_ready`, `local_access_paused` and `local_access_pausing`
(a pause that a failed read asked for and that has not begun yet), or what
the gateway answered: `local_busy` (it answered, but busy or with too few
of the compared values in time), `local_unreachable` (no answer at all),
`local_passwords_refused` (an answer its passwords do not decrypt) and
`local_invalid_answer` (an answer that is no answer of an iCom gateway).
`local_access_not_ready`, `local_access_unconfirmed` and
`local_access_pausing` pass by themselves, so they come with
`cloud_local_first_local_busy`, like `local_busy`; the others with
`cloud_local_first_local_unavailable`. A value the gateway does not answer
in time is left out of the comparison like a value it does not offer, and so
are the values not read within 30 seconds. Once the gateway answers busy, it
is asked for no further value (the local access keeps the pause the gateway
asked for), and the values read until then decide. A gateway without an ID
of its own also needs one live value (outdoor temperature, pressure or
starts), unless it offers none of them. When no value is left because the
gateway was busy or too slow, the comparison is refused (`local_busy`, or
`local_unreachable` without any answer).

Schema 46 adds fields, again without values, names or identifiers:

- `starts` in each entry under `connections[]` and `sources[]`: why the
  access or the source started since the integration started. `total`
  counts the starts, `recent` lists the last 10, each with `at` (the UTC
  time of the start as an ISO 8601 timestamp, to the second; unlike schema
  45, this schema contains such times), `reason` and `failure`. `reason`
  is a fixed code: `start` (the first start), `configuration_changed` (the
  options or the stored access changed it, or it was switched off and on
  again), `after_failure` (the previous attempt failed; `failure` is the
  error class only, for example `SourceFailure`), `source_ended` (a source
  ended on its own),
  `access_restarted` (its access started again, and the source with it),
  `requested` (a restart you confirmed in a repair) or `other`. `failure` is
  `null` for every other reason;
- `gateways[].faults.state_held`: `true` while the fault entities show the
  last confirmed fault state although the latest reads got no answer (see
  [validity of readings](reading-validity.md#display-values-of-several-readings));
- on a room controller: `point_shapes` in `rrc_programs.schedules`, the
  forms of the switch points by key names and value types (see
  [RRC program selection](#rrc-program-selection)), the reason
  `optional_key_type`, `confirmed_on` in `rrc_profile` (see
  [RRC room controller profile](#rrc-room-controller-profile)), the last
  reason without boost limits and its age in `contracts.absence`, and in the
  energy history the reasons `no_records`, `no_completed_days` and
  `all_series_empty` with the count `records_seen` (see
  [RRC room controller functions](#rrc-room-controller-functions)).

Schema 45 adds sections and fields, again without values,
names, times or identifiers:

- `gateways[].firmware_updates`: the reads of the firmware update list (see
  below);
- `gateways[].icom`: only for a gateway with the device type `icom`, the
  load profile, the component types of `/system/info`, the bus and the
  holiday rules (see [iCom gateways](#icom-gateways));
- `gateways[].switch_program_writes`: the writes of the weekly heating and
  hot water programs. `heating` and `dhw` count `writes_sent`,
  `writes_confirmed`, `writes_unconfirmed`, `writes_rejected` and
  `late_confirmed`; `read_back_delays` is the read-back schedule of a write
  and `last_read_back_seconds` the duration of the last confirmed read-back.
  `programs` has per program path `editable`, `edit_issue` (a fixed token
  such as `not_writable`, `unavailable`, `not_used`, `not_level_program`,
  `program_mode_unknown` (the circuit reports its program type, but it has
  no current reading), `level_not_listed` or `no_current_reading`, otherwise
  `null`) and `points_per_day`, the number of switch points of each weekday;
- on a room controller: the reasons why a program stays read-only
  (`rrc_contract.schedule_issues`, `rrc_programs.schedules`, see
  [RRC program selection](#rrc-program-selection)), the confirmation per
  function group (`partly_confirmed` with `confirmed_functions`, see
  [RRC room controller functions](#rrc-room-controller-functions)), why the
  boost settings have no limits (`boost_temperature_limits_issue`,
  `boost_duration_limits_issue`), `room_controller_absence` in the holiday
  block, and `overrides_active` counts only zones in the schedule mode;
- `start_counter.structure` describes the form of a start counter that
  reads as `invalid_structure` (see [Start counters](#start-counters)).

The p95 of the request metrics never exceeds the measured maximum, and the
stored discovery inventory keeps no values of private or identifier
resources.

Schema 44 adds `failures` to each entry under `connections[]` and `sources[]`.
It counts the failed attempts to connect an access or to start and run a
source since the integration started (after a restart or reload it starts
again at zero), with fixed codes only and never an error message, value or
identifier:

- `failures`: all failed attempts;
- `consecutive_failures`: failed attempts in a row since the last successful
  start (0 while it works);
- `last_failure`: the error class of the last failed attempt, for example
  `SourceFailure` for a failure the source reported itself, or the class of
  an unexpected error such as `KeyError`; `null` before the first failure;
- `last_failure_stage`: `connecting` or `running` for an access, `starting`
  or `running` for a source;
- `last_failure_phase`: the phase it went into, `unavailable`,
  `auth_required` or `unsupported`;
- `retry_seconds`: the pause before the next attempt while it is
  `unavailable`, otherwise `null`. Failed attempts in a row wait longer each
  time: 1, 2, 4, 8, 16 and then 30 minutes, at least as long as a pause the
  cloud asked for. A successful start resets the pause to one minute.

The first unexpected error of a series is logged once as a warning with its
error class; its details and all further failures are logged at debug level,
and the next successful start is logged as info.

Schema 43 adds `connection_reuse` to each local access under
`connections[].local[]`. Local reads keep an answered connection to the
gateway open and use it again within 4 seconds, so a new TLS handshake is
only needed after a pause, a failure or an address change. The certificate
pin is checked on every new connection before anything is sent, and a kept
connection is only used again with the same pin. The section counts since
the local access started (after a restart or reload it starts again at zero)
and contains only counts, durations and fixed codes:

- `mode`: `keep_alive`, or `new_connection_per_read` while the automatic
  fallback is active;
- `measured_seconds`: how long the counts have run;
- `tls_handshakes` and `tls_handshakes_per_hour`: certificate inspections
  plus new connections for requests (`null` during the first minute);
- `new_connections` and `reused_connections`: requests that opened a
  connection and requests that used a kept one;
- `closed_by_gateway`: answers with which the gateway announced that it
  closes the connection;
- `reuse_failures`: failures on kept connections by kind, `closed` (closed or
  reset before an answer), `timeout` or `invalid_response`. A read whose kept
  connection was closed before an answer is not paused or counted as a
  connection failure; it is reported under `deferred_reasons` as
  `reused_connection_closed` and read again with a new connection. An answer
  broken off on a kept connection is handled the same way and reported as
  `reused_connection_cut`; HTTP 408 counts as a `timeout`;
- `fallback_active`, `fallback_reason` (the kind of failure that started the
  last fallback), `fallback_remaining_seconds` and `fallbacks`: three
  failures on kept connections within 15 minutes switch to a new connection
  per read, the behaviour before keep-alive, for 30 minutes, a repeated
  fallback for one and then two hours. The first fallback is logged once as a
  warning;
- `fallbacks_ended_by_link_failure` and `reuse_failures_with_link_failures`
  (schema 57, #186): failures on kept connections within 15 minutes after a new
  connection failed (no TCP connection or TLS handshake in time, or refused)
  belong to a weak link and start no fallback; they are counted here. Such a
  failure also ends a running fallback at once, counted in the first one;
- `overlapping_reads`: reads that started while another read was still
  running, to judge whether two parallel reads are still needed;
- `response_times_by_connection`: for answered reads over a `new` and a
  `reused` connection the number of samples and the median, 95th percentile
  and maximum in milliseconds of the last 256 reads. These are response times
  as defined below.

Each local access under `connections[].local[]` also reports `start_spacing`,
the spacing between the starts of two local reads (see
[local polling](local-polling.md)): `base_ms` (100, the shortest spacing), `brake_active`,
`brake_reason` (`timeout` or `server_error`), `brake_remaining_seconds` and,
under `tracks`, for `signals` and `data_points`: `current_ms` (the spacing
of the track in effect now), `average_response_ms` and `response_samples` (the
average **gateway time** of the last 32 answered reads of the track and their
number, which the latency brake follows; `null` before the first answer), and
`average_read_ms` and `read_samples` (the average end-to-end time of the last
32 reads of the track, from their start until their result was handled). It
is `null` while the local access is not running. Next to it, `read_load`
(schema 55) gives the load of each track.

The local access uses two kinds of times, always in milliseconds:

- the **response time** of a read (`response_times`,
  `response_times_by_connection`) runs from the start of the read until it is
  complete: the body is read and decoded, or an error answer is closed. It
  includes setting up the connection but not the wait for the spacing between
  two requests and not saving a pause afterwards. A read that timed out counts
  with the time until the timeout;
- the **gateway time** (`start_spacing.tracks.*.average_response_ms`,
  `response_phases.gateway_wait`, `gateway_wait_by_track`,
  `signal_list_gateway_wait`) runs from sending the request headers until the
  response headers arrive.

`response_phases` splits the answered reads of the last 256 into
`connection_setup` (from the start of the read until the request headers are
sent: address check, a certificate inspection when needed, a new TCP and TLS
connection), `gateway_wait` (the gateway time) and `body_and_decode` (reading
and decoding the body, or closing an error answer), each with the number of
samples and the median, 95th percentile and maximum. The three phases of a
read add up to its response time. Time in which Home Assistant was busy with
other work counts in the phase it falls into. `gateway_wait_by_track` gives
the gateway time of the same reads per track (`signals`, `data_points`) and
`signal_list_gateway_wait` that of the signal list `/signals` alone, with the
same figures.

Schema 43 also reports how often readings are requested now, again as counts
without paths, values or identifiers:

- each local access under `connections[].local[]` adds
  `signals_read_hourly_unused`: local signals read only hourly because every
  entity that shows them is disabled, and
  `signals_read_hourly_without_entity`: local signals read only hourly
  because no entity shows them at all, such as identifiers (see
  [local polling](local-polling.md));
- each gateway `runtime` adds `early_read_paths` (paths read a few minutes
  before their group's deadline to fill batches that are sent anyway),
  `local_served_paths` (paths whose entities show the local value, so their
  cloud copy is read at the slower rate), `local_served_interval_seconds`
  (that rate, 900), `switch_reads_pending` (cloud copies still to be read at
  once after their entity switched back to the cloud value or became enabled
  again), `controls_slowed_unused` (controls read with the slow values
  because all their entities are disabled), `heat_source_collections_unread`
  (a heat source's own counters of heating and hot water that neither an
  entity nor a calculation needs and that are not read; they keep the energy
  group in `polling_groups` and do not count in `resources_expired`), `explicit_refreshes_full` and
  `explicit_refreshes_control_only` (explicit refreshes, such as the "Update
  entity" action, that read every group, and those within
  `explicit_refresh_gap_seconds` of the last full one that read only the
  controls); see
  [request behavior](request-behavior.md) and
  [source selection](source-selection.md#cloud-reads-while-local-values-are-shown);
- each gateway `runtime` adds `radio_rotation` (#131, the radio devices read
  in turn, see [request behavior](request-behavior.md#radio-devices-read-in-turn)):
  `devices`, `paths`, `devices_per_turn`, `devices_per_minute`,
  `turn_seconds`, `round_seconds` (`null` without radio devices),
  `next_turn`, `turns_taken`, `catch_up_devices` (devices read outside
  their turn after a missing or expired reading), `full_reads` (explicit
  refreshes that read every device) and `server_error_pauses`; counts and
  seconds only, never a device ID;
- `inventory.polling_groups` and each capability's `poll_group` give the
  group a path is actually polled in, so a control read with the slow values
  counts as `slow`.

In `observation_pairs`, schema 43 also counts any other pair that differs
after more than 60 seconds as `changed_between_reads`, not only counters that
counted on: such a value most likely changed between the two reads, which
happens often now that the cloud copy of a locally shown value is read every
15 minutes. `differ` and `differing_measurements` therefore report readings
that disagree within one poll period, and counters that went backwards. The
`write_checks` keep their meaning: a local read-back that does not confirm a
written value counts as `differ` however long after the write it arrived.

Schema 42 extends existing sections, again without values, addresses or
identifiers:

- each local access under `connections[].local[]` adds `condition_changes`
  (the last 20 changes of its condition with UTC time and a fixed reason),
  `failures_by_class` (`timeout`, `tls`, `not_found`, `http_4xx`, `http_5xx`,
  `connection` or `other`), `response_times` (number of samples and the
  average, 95th percentile and maximum in milliseconds of the last 256 reads)
  and `deferred_reasons` (reads not sent, by reason, for example `busy` or
  `paused`). `undeclared_values` appears once a readable resource answered
  with a value its pinned schema does not list yet; it counts such readings,
  never the values. `server_errors_by_template` (#168) appears once the
  gateway answered a server error (HTTP 5xx): the number per path template
  (for example `/devices/{deviceId}/rfErrorCause`), never an ID or a value,
  for at most 32 templates (the rest as `other`). A path that never gave a
  value and answers a server error shows the problem `service_unavailable`
  under `resources`; it pauses only itself, not the access, unless it is the
  second server error in a row (see
  [local polling](local-polling.md#errors-storage-and-limits)). A path that was read once but has no expiry of its own, such as
  the signal list, shows the freshness `read`;
- `observation_pairs` adds the result `changed_between_reads`: a counter
  whose later reading is higher in at least one part and lower in none, read
  more than 60 seconds apart, most likely counted on between the two reads.
  `differing_measurements` names the catalog measurements of pairs that
  really differ, and `maximum_receive_gap_seconds_by_class` reports the
  largest receive gap per local polling class, so rarely read values no
  longer hide the gaps of live readings;
- each gateway `runtime` adds `p95_poll_duration_ms` and
  `poll_duration_samples` (the 95th percentile of the last 200 cloud cycles),
  and `capability_attempts` adds `failed` and `paths_failing` (paths whose
  latest attempt failed);
- `startup_data.paths` gives the same masked path an `index` when it occurs
  more than once, for example the product names of two devices, and the
  fault paths are masked like all other paths;
- `local_plant_view` adds `listed_at_most` and `omitted_entries`, the number
  of entries its lists leave out, next to `truncated`.

Schema 41 adds `views_without_cloud`: one entry per plant that is shown
without a running cloud source. `kind` is `dormant` (a switched-off cloud
access shown from its stored inventory), `held` (the cloud access was switched
off while running), `local_plant` (shown from the local readings alone),
`target_view` (a system whose cloud access was removed) or `kept_for_cloud`
(kept for local readings while a cloud that is expected back needs a new
sign-in or does not answer). `local_list_decides` tells whether the local
error list alone decides the faults, `local_list_current` whether it is
current. `entities` and `entities_available` count the enabled entities of the
plant and those with a state, `active_faults` the active faults. The section
has no identifiers or values.
Since schema 53, `entities_without_value` lists the enabled
entities of the plant that are unavailable or unknown (a button, an event or a
scene only when unavailable): `count` (all of them), `listed_at_most` (100) and
`entries`, sorted by path template and key, entities with a reading first.
Each entry has `platform`,
`translation_key`, `key` (the part of its unique ID after the gateway, masked
like a path: `hc1` becomes `{hc}`, a part that looks like an identifier is
hidden), `path_template` (the masked path of its reading, `null` for an
entity without a reading of its own), `state` (`unavailable`, `unknown` or
`not_loaded`), `reason` and `device_code`. `reason` is `forbidden` (403),
`not_found` (404), `timeout`, `expired`, `malformed` or `failed` for the last
failed read, `stale` when the last read did not confirm the value (also a
reading skipped for the cycle budget, not supplied right now by the local
access or whose source stopped), `not_read` for a known reading not read yet
(also one known only from the stored inventory), `not_offered` for a reading the gateway does
not offer, `no_reading` when no known reading belongs to the entity (a
calculated value, or a reading neither the search nor the survey of the tree
names) and, with a current answer, for an iCom gateway read in
full through its local access the display code of the entity's rules (as
`display` below, such as `error_marker` or `placeholder`); `not_shown` when
those rules would show the value (the entity is empty for another reason) or
for another gateway.
`device_code` names the error entry of the state list for `error_marker`
(`open`, `short`, `overflow`, `underflow`, `invalid`, `na` or
`low_flow`), else `null`. Never an entity ID, a name or a value; an error
gives `{"error": "unavailable"}` for this field only. Every gateway's `faults` section also
counts the room devices' own error lists under `device_errors` (`lists`,
`active`, `inactive`, `other`), without device numbers or error types.

Schema 40 adds `local_plant_view` per installation that has a local access
next to a running cloud access. It is a preview of operation without the
cloud: it works out which entities the current local readings alone would
give and compares them with the cloud's entities and the entity registry. The
section is only calculated for the report; it creates no entities, sends no
requests and changes no availability.

- `local_readings`, `cloud_form_resources` (readings of the pair catalog or of
  a path this cloud offers that give the same entities, with the same IDs, as
  the cloud), `local_sensors`
  (all other readable readings, by the rules of the
  [local-only readings](entities.md#readings-only-the-local-access-provides);
  `local_sensors_reviewed` and
  `local_sensors_enabled` count those with a reviewed meaning and those
  enabled by default) and `templates_compatible` (cloud readings that match
  type, unit and allowed values of the local reading);
- `skipped`: counts per reason a local reading gives no entity, for example
  `private` (identifiers, addresses, names, network or update data), `text`
  (free text), `multipart` or `unsupported_shape`;
- `counts`, `matching`, `only_local` (entities only the local access could
  give), `needs_cloud` (entities that need the cloud, such as controls, with
  `needs_cloud_domains`), `supplemented` (since schema 53: on an iCom
  gateway, the entities the local access feeds for readings the cloud refuses,
  see `local_supplements`),
  `local_only_with_cloud_path` (readings of paths the
  cloud offers that still become local-only sensors, because the cloud form
  gives no entity) and `mismatches` (differences in unit, device
  class, state class or allowed values; for entities only the registry knows,
  the unit is not compared when the device class matches, because Home
  Assistant may show it converted, for example in °F). Entities are listed as platform and
  unique ID without the gateway ID, for example
  `sensor:heatingCircuits:hc1:currentRoomSetpoint`; unrecognized installation
  IDs are replaced by placeholders. Lists hold at most 150 entries
  (`truncated`), the counts are complete. Optional per-source entities are
  only counted (`per_source_entities`). If the preview cannot be calculated,
  the installation shows only `error: unavailable`; the rest of the report is
  unaffected.

Schema 39 adds `discovery_recovery` to every gateway. It shows whether parts
that were discovered before were missing after the start-up discovery and how
the search for them went:

- `state`: `none` (nothing known before and nothing missing), `complete`
  (nothing missing), `pending`, `hourly` (since schema 53: parts known
  before, searched every hour after the schedule; in some earlier reports of
  schema 53 `daily`, once a day), `recovered` or `given_up`;
- `reference_resources`, `missing_at_start`, `missing` and `recovered`: counts;
- the parts include the late reads of the last discovery (below refused
  directories, the readings the cloud does not list, the targeted reads)
  that a failed request left unread; `missing_reasons` shows the category of
  that request, or `not_attempted` for those that were still waiting;
- `missing_templates`: path templates without installation IDs, for example
  `/system` or `/heatingCircuits/{hc}`, at most 20;
- `missing_reasons`: counts per result category of the start-up discovery, for
  example `http_404`, `timeout`, `malformed` or `not_referenced` when a
  container answered without the reference;
- `attempts`, `attempts_planned`, `postponed` (rate limits, and searches that
  got no answer or ended with a 5xx failure of the whole cloud), `last_result`
  and `next_attempt_in_seconds`. A search in which a missing path answers
  HTTP 5xx got an answer and uses an attempt. `postponed` counts the
  postponements in a row; an answered search sets it back to 0. A search the
  request gate of the Open Web API held back was not sent: it uses neither an
  attempt nor a postponement (`last_result` `deferred`), the schedule waits
  meanwhile, and the search asks the gate again after 5 minutes. What such a
  search found before the gate held it back (in level `low` only the core
  parts are read) counts as an answered search.
  In the state `hourly` it counts only rate limits in a row, so a search
  without an answer sets it back to 0 as well. After 24 postponements in a row
  the series ends with `state` `given_up` and `last_result` `unanswered`; unlike
  a series that used up its attempts, the parts stay expected at the next
  start. Parts known before go on with `hourly` instead, in both cases. While
  parts known before are missing, `next_attempt_in_seconds` is never more than 3600 after the first hour, also between the steps of the
  schedule: those searches look only for the parts known before and count in
  `attempts`, not in the steps of `attempts_planned`.

`startup_inventory` shows how the gateway started: `mode` is `live` or
`inventory` (the cloud did not answer during start-up and the saved resources
were used), with `reason` (for example `gateway_list_timeout`,
`gateway_not_listed` when the answered gateway list did not contain the
gateway, or `discovery_rate_limited`), `inventory_age_hours`, `discovery_attempts`,
`discovery_result` and `next_discovery_in_seconds` for the discovery that
follows the first working cycle. A discovery the request gate of the Open Web
API held back was not sent: it uses no attempt (`discovery_result`
`deferred`), and the discovery asks the gate again after 5 minutes.

`firmware_changes` shows firmware updates: `changes_while_running`,
`changed_since_last_start`, `last_change_age_seconds` and the discovery a change
triggers (`discovery_attempts`, `discovery_postponed`, `discovery_result`,
`next_discovery_in_seconds`). A discovery the request gate of the Open Web API
held back uses neither an attempt nor a postponement (`discovery_result`
`deferred`): it asks the gate again after 5 minutes and goes on with the run
it began. The gateway runtime adds
`changed_contracts_detected`, the number of known readings that changed their
value type (for example text instead of a number) since discovery. See [compatibility](compatibility.md).

`firmware_updates` shows the reads of the firmware update list (see
[entities](entities.md#firmware-update)) once the update platform started
them: `active`, `result` and `results` (counts per class: `ok`,
`endpoint_refused` for HTTP 403, 404 or 405, `not_listed`, `schema_issue`,
`rate_limited`, `no_answer`, `unexpected_status`, `sign_in_required`,
`error`), `attempts`, `held_rounds` (rounds the cloud state held back without
a request), `last_attempt_age_seconds`, `last_answer_age_seconds`,
`next_read_in_seconds`, `shown`, `restored` (the shown answer is the one kept
from before the last restart), `installed_version`, `update_version`,
`update_offered`, `update_state`, the number of `release_notes_links` and
`auto_update_enabled`/`auto_update_changeable`. It never contains the gateway
ID or a link; a version that does not look like one shows as `other`. The
request metrics count these reads as `firmware_updates`.

`cloud_signals` (schema 53) appears for a gateway of the K30/K40
family (K30 RF, K40 RF, MX300, MX400). The local access of a K40 lists
internal values of the controller below `/signals`; this block shows whether
the cloud offers them too. Ten minutes after the start and then once a day,
`/signals` is read through the cloud; only when it answers with a list, the
listed signals follow, at most 30 per request and one request per cycle,
never during a cloud pause. It holds `outcome` (`ok`, `refused` for HTTP
403, 404 or 405, `no_list`, `no_answer`, `server_error`,
`unexpected_status`, `sign_in_required` or `error`), `status`, `attempts`,
`listed`, `names_left_out` (entries of another form, or more than 256),
`read_age_seconds`, `running` and `signals`: per signal its `name`, `type`
and `unit`, or `status` when it gave no answer. A `value` is shown only for
the supply and room setpoints of a heating circuit
(`SC.HCn.FlowTempSetp`, `SC.HCn.RTSD.CurrentRoomTempSetp`,
`SRC.HCn.FlowCtrl.ReqFlowTemp`) and its eco prevention and heat-up
optimisation states, and only as a number, true/false or a text the signal
offers; never for any other signal. No entity is created from it. The request
metrics count these reads as `signals`.

`direct_probe` (schema 56) inside `cloud_signals` shows the direct reads of
a few known signals when the cloud refuses `/signals` (HTTP 403, 404 or
405): in the cycle after the refused list, one bulk request reads at most 8
of `SC.HCn.FlowTempSetp`, `SRC.HCn.FlowCtrl.ReqFlowTemp`,
`SC.HCn.RTSD.CurrentRoomTempSetp` and `SC.HCn.RTSD.PreventionEcoModeActive`,
each name for every heating circuit of the gateway before the next name. A
refused signal is asked again only with the next list, the next day; a
failed request an hour later, after three failures in a row with the next
list. A gateway whose local access reads the signals itself sends no such
request. It holds `outcome` (`ok` when at least one signal answered,
`refused` when all were refused, or the class of a failed request),
`status`, `attempts`, `read_age_seconds`, `pending` and `signals`: per
signal its `path` and `status` (the gateway's answer), and with an answer
`type`, `unit` and `value` under the same rules as above. No entity is
created from it; the request metrics count it as `signals`.

`system_update_logs` (schema 52) appears for a gateway
whose software update report (`/system/update/report`) was read. It holds
the last 50 log lines of the report, at most 200 characters each:
`log_lines` with `module` (the position of the module in the report, never
its ID), `time` (to the second, UTC) and `text`, and the counts
`log_lines_total`, `log_lines_considered` and `log_lines_removed` (lines
without text or with nothing harmless left). Each line is reduced by an
allowlist: plain words, short numbers and codes, versions, times, dates and
punctuation stay; links (with their query), e-mail addresses, IPv4, IPv6 and
MAC addresses and UUIDs become `[url]`, `[email]`, `[ip]`, `[mac]` and
`[id]`; the value after a keyword such as serial number, gateway ID, token,
password, user or location becomes `[id]` or `[redacted]`; longer numbers,
several numbers in a row and anything else (other characters, control
characters, paths) become `[id]` or `[redacted]`. With such lines the
`privacy` block names `contains_raw_resource_values` with the scope
`allowlisted_technical_metadata`. The log lines never appear in the log of
the integration, a state or an attribute, and the stored inventory keeps only
their number.

The discovered resources are kept per gateway in
`.storage/bosch_buderus_heating.discovery_inventory.<entry>`, only on the Home
Assistant host and deleted together with the integration entry. The file is
not part of diagnostics. It keeps no values of private or
identifier resources (for example the gateway serial number, the UUID or the
module serial numbers of `/system/info`), only their description; an older
file loses those values the next time it is saved. After a start from this
file, a known device keeps the serial number, model and versions its device
page shows until the values are read again.

Schema 38 adds `update_load` with process-wide counts and whole milliseconds
since Home Assistant started: garbage collections per generation, their total
and longest duration, collections of at least 100 ms in total and during entity
update passes, and the number, average and longest duration of update passes,
how many took at least 400 ms (Home Assistant's threshold for a slow state
update) and the largest number of entities in one pass. It helps to tell
whether a slow state update came from Python's garbage collector or from the
integration. It contains no paths, values or identifiers. Since
schema 53 it also counts the changes of local
readings that waited for a combined update (`local_updates_combined`) and
those combined updates (`local_combined_passes`), also
those of a plant shown from its local readings alone; see
[request behavior](request-behavior.md#normal-polling-and-request-savings).

Schema 37 adds `observation_pairs[].local_values.write_checks` (per catalog
measurement: local read-backs after a confirmed cloud write that agree, differ,
are incomparable or arrived too late) and the cloud reason `older_than_write`.
See [source selection](source-selection.md#writes).

Schema 36 adds `observation_pairs[].counters` (per counter measurement: shown
source, source switches and prevented switches) and `counter_evidence` (equal
or different, largest relative difference in percent, finest reported step per
source and receive-time gap), without absolute counts. See
[source selection](source-selection.md#counters).

Schema 35 adds `cloud_reason_measurements`: for each reason in
`cloud_reasons`, the names of the affected measurements from the pair catalog
(for example `room_setpoint_current`), without values, paths or identifiers.

Schema 34 adds `cloud_reasons` to `observation_pairs[].local_values`: how many
eligible entity sources use the cloud because the option is off
(`option_off`), the cloud source is stopped (`source_stopped`), the local
reading is not current (`local_not_current`), invalid (`local_invalid`), of
another type, unit or shape, or not convertible. A list with an entry that is
not declared, or a text the cloud does not declare, counts as
`unknown_entry`; a local shape the entity cannot take
counts as `shape_differs`, never as `local_invalid`. See [source selection](source-selection.md).

Schema 33 adds the [validity of readings](reading-validity.md): each gateway
`runtime` reports `validity_limits_seconds` per polling group and
`resources_expired`, the number of readings currently past their limit.
`observation_pairs` adds `incomparable_units`, the unit combinations of pairs
that differ only by unit (for example `-|kWh`), without values or paths.

Schema 32 adds `observation_pairs` per installation, comparing verified cloud
and local reading pairs without values, paths or identifiers. Its `local_values`
part shows whether local values supply existing entities and how many eligible
entity sources use the local or the cloud value. See
[observation pairs](observation-pairs.md).

Schema 31 adds `authentication` for investigating repeated sign-in requests. It
was introduced with schema 28. Managed entries report it per cloud connection;
legacy entries and entries without a running setup report a list of their
saved cloud accesses. It is built from memory and local storage, without a
cloud request, so it does not depend on a working sign-in. It contains:

- `current`: remaining access-token lifetime in seconds, whether a refresh
  token exists, its relation to the recorded history, the granted scope names
  and whether renewal stopped after a rejection;
- a start after a rejection is recorded as `credentials_loaded` with reason
  `retry_after_rejection`;
- `events`: the last 60 sign-in events with UTC time and age. Starts record
  whether the stored refresh token is the newest known one. Renewals record
  their trigger (`expiry` or `access_token_rejected`), duration and outcome,
  and on success the reported access and refresh lifetimes, whether a new
  refresh token was issued and whether it was saved; where the answer named
  no usable lifetime, `access_token_expiry_source` says where it came from
  (`expires_at`, `access_token` or `default`);
- for a rejected renewal: HTTP status, OAuth error code, a sanitized
  description of at most 120 characters, body format and content type. The
  same fields appear for a renewal that was refused without a definite OAuth
  error (outcome `failed`, `error_type` `RefreshRefused`); such a refusal is
  retried later and does not ask for a new sign-in;
- `presented_refresh_token`: whether the rejected token was the newest known
  one, how long ago it was first seen, how often it had been presented before
  and whether the service had accepted it before;
- `issued_refresh_tokens` and `counters`: anonymous rank, source, age and use
  count of recently seen refresh tokens, plus totals per outcome.

Refresh tokens are recognized through an HMAC fingerprint whose random key
stays in Home Assistant's local `.storage` folder. Neither the key, the
fingerprints nor any token are exported. Long opaque strings and anything
resembling an e-mail address are removed from the service description. The
original cloud access keeps its existing
`.storage/bosch_buderus_heating.auth_history.<entry>`, so its history
continues; further accesses use `auth_history.<entry>.<connection>`. Removing
an access or the entry deletes its history. It survives restarts, so the
history starts with the first version that records it.

A rejected renewal is also written to the Home Assistant log as a warning that
starts with `SingleKey ID rejected the token refresh`. A start with stored
sign-in data older than the newest received token and a refreshed token that
could not be saved are logged as warnings as well.

Schema 30 adds `cloud_pause` to each managed cloud connection: whether a
server-requested pause is active, its remaining seconds, whether it was
restored after a restart and whether pause storage is available. See
[cloud pauses](cloud-pauses.md). Each gateway `runtime` adds
`maximum_poll_duration_ms`, `poll_interval_seconds`,
`polls_longer_than_interval` and `cycles_over_budget` (cycles that stopped
starting requests after 50 seconds); `request_metrics.slot_wait` reports how long
requests waited for one of the three shared request slots. See
[capacity with several systems](request-behavior.md#capacity-with-several-systems).
Without a new schema number, `request_metrics.timeouts_seconds` lists the
limit of each kind of request: `connect`, `read` (60 s), `write` (30 s) and
`token` (90 s).

Without a new schema number, each gateway `runtime` adds `cloud_hold` (the
limits of the display hold over a short cloud blip, whether values are held now,
the failed refreshes in a row, and how many holds started and expired) and
`last_failed_refresh` (when the last refresh with failures ran, whether the
whole refresh failed and its category, and for each failed reading, at most ten,
the path template, HTTP status, category and count; no identifiers, no
values). A discovery that fails before any reading (for example a rescan)
writes a report of its own with the category and no paths. The report stays
until a later refresh fails again. The air
conditioner (`pointt_air_conditioners[]`) and wallbox (`wallboxes[]`) reports
of a PointT gateway and each additional cloud connection (`bacon`) add their own
`cloud_hold` with the same keys (`grace_cycles`, `grace_max_seconds`,
`holding`, `failed_cycles_in_a_row`, `holds_started`, `holds_expired`); the
room controller entities (zones, radio devices, boost, hot water, program
selection) use the `cloud_hold` of the gateway `runtime`. See
[a short cloud blip](reading-validity.md#a-short-cloud-blip). A refresh that
failed because the sign-in service did not answer has the category
`sign_in_unavailable` (and the same category for each reading); it is no gateway
failure, so it neither counts for the gateway protection pause nor starts the
fallback request.

Also without a new schema number:

- each local access under `connections[].local[]` adds `pauses_total`,
  `pauses_by_reason` (fixed reason codes, at most 12, the rest as `other`) and
  `last_pause` (UTC time and reason). They count every pause that began since
  the access started, beside the last 20 changes in `condition_changes`, so a
  series of short pauses over hours stays visible. A change of the reason during
  one pause is not counted again; from schema 56 on, a pause lasts until a
  read succeeds again, so the steps of one outage count once;
- for a sign-in whose renewal was rejected after earlier failed attempts with
  the same refresh token, the rejection event adds `failed_before_rejection`
  (at most the last 5 attempts: `outcome`, `error_type`, `http_status` when
  there was one and `duration_ms`) and `failed_before_rejection_total` (how many
  failed attempts that token had in all). It shows at once whether the earlier
  attempts timed out or got a server error. Only fixed codes and numbers are
  kept, no token and no text of the service;
- each renewal event adds `answer_timeout_s` (how long it waited for the
  answer) and, for a repeated try within one renewal, `retry`. A failed try
  without an answer adds `failure_case`: `not_sent` (no connection, the
  request never left) or `answer_lost` (sent, but no answer), and
  `retry_in_s` when the next try follows at once; the counters add
  `refresh_not_sent` and `refresh_answer_lost`. A rejection after a lost
  answer with the same refresh token adds `after_lost_answer: true` (counter
  `refresh_rejected_after_lost_answer`), the entries of
  `failed_before_rejection` carry their `failure_case`, and `current` adds
  `rejected_after_lost_answer`.

Schema 23 adds aggregate Midea Climate Series identification and stream
freshness counts under `air_conditioners`. No climate settings, values or
identifiers are included. See [air conditioners](bacon-air-conditioners.md).

Schema 22 adds counts of identified Midea/RWH water heaters and current
metadata/sensor streams. These counters describe the received data, not
registered HA entities. No device values, model strings or identifiers are
included. See [water heaters](bacon-water-heaters.md).

Schema 21 adds aggregate connection information for additional cloud devices.
It includes selected and available device counts, received-state counts,
connection error categories and unconfirmed-command counts. It omits device
identifiers, names, network details and message contents.
See [the connection foundation](bacon-connection.md).

Schema 19 adds holiday format flags for modern, ICOM and WDDW2 resources.
They report available contracts without dates, names, assignments, current
modes or temperatures. Calendar write availability includes editable ICOM
slots even when there is no free slot. Unknown holiday slot identifiers are
redacted. See [older holiday formats](legacy-holidays.md). On a room
controller the block also has `room_controller_absence`: its calendar, away
mode and boost are reported under `rrc_features.contracts.absence`, not
here.

Schema 18 added `duration_contract` and `collection_contract`. Duration
diagnostics expose schema eligibility, a canonical source unit, the source
of a default unit, conversion to hours and fixed validity reasons per part.
Collection diagnostics explain why the DHW monitor collection is not a scalar
and that its advertised references are read separately. Current readings and
unknown unit text are excluded. See [read contracts](resource-contracts.md).

Schema 17 added validation details for the WDDW2 safety state without its value.
It retains the schema 16 water-softener device profiles, schema validation and local
entity registration information. For each known softener resource it
distinguishes an unregistered entity from a disabled, unloaded, unknown or
unavailable entity. Entity names, entity IDs and state values are omitted.
See [water softeners](water-softener.md) for the evidence and remaining
physical-device checks.

Diagnostics remain downloadable while the first integration setup is still in
`setup_retry`. Before runtime initialization they contain only redacted config
metadata and no gateway data. Once the runtime exists, they also include
request metrics and any partially initialized gateway coordinators.

## Managed connections

Schema 28 adds diagnostics for the prepared version 4 owner. Connections,
targets and source bindings use export-local numbers, including disabled or
removed access with retained targets. Request metrics and additional-cloud
diagnostics stay separate per cloud connection. Gateway and wallbox reports
reference their connection and target numbers. The export includes no stable
identifiers, credentials, endpoint addresses or user-defined names and makes no
additional API requests. Existing reviewed technical metadata remains governed
by the same allowlist.

Normal version 4 setup uses these diagnostics after migration. Schema 29 adds
local source conditions, fixed failure codes, request counts, discovery progress,
remaining pauses and per-resource age, target interval, actual interval and
availability. Device and signal paths use catalog templates to hide dynamic IDs.
It contains no local values, credentials or system module identities and performs
no extra requests. See [managed local access](local-runtime.md).


<!-- site:user -->

## Download diagnostics

1. Open **Settings → Devices & services**.
2. Open **Bosch/Buderus Home Comfort**.
3. Open the three-dot menu **⋮** next to the entry (under "Hubs").
4. Select **Download diagnostics** (German: **Diagnosedaten herunterladen**).

The file name starts with `config_entry-`. Only this file holds the paths,
the answers of the gateway (such as 403 or 404) and the local access; the
diagnostics of a single device (below) do not.

Always review the file before publishing it. Automatic redaction is an
additional layer of protection, not a replacement for reviewing a file before
attaching it to a public issue.

If one part of a gateway's report meets an answer of an unexpected shape, that
gateway appears only as `{"label": "gateway_<n>", "error": "unavailable"}`
(with a debug message in the log); the other gateways and the rest of the
download stay complete.

### Diagnostics of one device

Each device page also offers **Download diagnostics**. The report of a
device holds the same `diagnostics_schema` and `privacy` block as the report
of the integration, since schema 53 a `note` (in English) that the details
are only in the diagnostics of the entry and how to download them, and, for
this one device only: whether it has a parent
device and is disabled, the number of its entities and of those disabled, the
entity counts by domain and by state (`value`, `unknown`, `unavailable`,
`disabled`, `not_loaded`), and one row per entity (at most 500; then
`entities_truncated` is true) with its domain, its translation key, its
entity category, why it is disabled and the kind of its state. It contains no
reading, name, entity ID, unique ID or serial number, and no firmware text
except the software version of a component device (below). Its schema number
is the one of the report of the integration.

The report of an optional component device (see
[System components](system-components.md#component-devices-optional)) adds
the block `component`: `place` (place key), `place_number`, `type_number`,
`type_name` (from the component table), `role`, `basis` (of the type),
`role_basis` (of the role, for example `expected` for a role not yet
confirmed by a reading), `version` (the
software version shown at the device: the whole text the component
reports in the list shown, none when two components of the same type at the
same place report different ones), `reported` (listed now) and `count` (rows of this type at
this place). With a version, the privacy block sets
`contains_raw_resource_values: true` with
`raw_resource_values_scope: allowlisted_technical_metadata`.

### System health

Home Assistant's **System health** (**Settings → System → Repairs → ⋮ →
System information**) shows three lines for this integration, taken from what
the connections already know and without a request: `cloud_accesses` and
`local_accesses` count the accesses by state (for example `connected: 1` or
`paused: 1`) and `last_successful_update` is the time of the last successful
reading over any access, or `none yet`. It names no identifier or address.

## Open Web API

An entry with an Open Web API access reports it under `connections[].access`:

- the phase of the access (for example `ready`, `unavailable` or
  `auth_required` when a new key is needed), whether a key is held, the
  rights of the key (`permission`, for example read only after a refused
  change) and whether the access has ended;
- the list of gateways: how many the key reaches and of which kinds;
- per gateway its state, its kind (K30 or K40), how many paths the gateway
  does not offer or refuses and when the next check is due;
- the daily requests of each gateway: the level (how many of the daily
  requests are left), the estimated free requests, the share for this
  integration, the own requests of the last 24 hours per purpose (for example
  values, settings, changes, recordings), the requests of other programs in
  the last 24 hours as far as the free requests show them (`foreign`), the
  part of the estimated shortfall after a restart that these requests explain
  (`explained`, not counted again as own requests) and whether a pause runs;
- counts of the errors per category, the category of the last error and how
  often the answers carried no usable `RateLimit` values.

The key never appears in the diagnostics, and neither does the request ID
(`requestId`) of an answer. Each gateway appears as a running number
(`gateway`) instead of its ID. Downloading the diagnostics sends no request
to the Open Web API and uses none of the daily requests
([Open Web API](open-web-api.md#daily-requests)).

## Included information

- selected brand and number of configured gateways;
- anonymized device class such as `k40`, `k40rf`, `mx300`, or `mx400`;
- concrete canonical logical paths such as
  `/heatingCircuits/hc2/operationMode`, while device identifiers and
  unrecognized dynamic IDs remain redacted;
- resource type, unit, polling group, maturity, default activation, and
  writeability;
- counts of allowed options, references, and structured subvalues;
- scalar-control eligibility and a specific rejection reason, known advertised
  enum options, and numeric bounds for released controls;
- availability, freshness, error category, and consecutive failure count;
- per-resource polling-pause state and remaining pause time in seconds;
- whether a supported scalar resource currently provides no value;
- bounded counts of undeclared enum values observed after entity creation;
- counts of active negative pauses, rate-limit backoff, and circuit-breaker
  state;
- aggregated request and polling metrics;
- a bounded, sanitized log of recent PointT HTTP attempts.
- supported fault-resource templates, active fault and notification counts,
  severity counts, known active codes, last successful fault read, and parser
  status.

The report explicitly excludes current measurements, settings, and energy
values. It also excludes raw notification payloads and installation-specific
component IDs. Error codes remain visible because they are required to match a
diagnostic report with the appliance display.

<!-- site:end -->

## Start counters

Schema 15 adds `start_counter` to start-counter capability entries. It reports
`schema_supported`, `schema_rejection_reason`, `error_metadata_valid`,
`error_marker_count` and a `readings` map for the scalar or known parts.
Reading statuses include `valid`, `missing_value`, `not_numeric`, `not_integer`,
`not_finite`, `out_of_range`, `device_error_value`, `invalid_error_metadata`,
`invalid_structure`, `conflicting_values`, `not_read` and `unavailable`.
No current counts, raw marker numbers or unknown field names are included.
When a part reads as `invalid_structure`, `structure` describes the form of
the reading without values: `reason` (`item_not_object`), `value` and
`values` as types, list lengths and key names (for example
`list[2]<dict{ch:int,total:int}|int>`; a key that does not look like a plain
name shows as `?`), and `values_count`. It helps to learn a counter form
that the integration does not read yet. A list of up to eight objects in
`value` is read as the parts of the counter, so this form does not show as
`invalid_structure`.

The per-gateway `start_counter_recovery` section reports registered-path count,
paths waiting for their first response and whether the shared path budget
prevented recovery. Existing per-resource pause information still explains
deferred reads. The inventory exporter accepts schema 15 and continues to
discard technical values and additional counter details. See
[start-counter behavior](start-counters.md) for examples and limitations.

## Missing controls

Schema 15 retains `control` under each entry in `gateways → capabilities`.
The same assessment drives the select, number, and switch implementations:

- `platform`: the principal control type or `null` for unsupported paths;
- `eligible` and `rejection_reason`: whether the current metadata supplies a
  valid write contract, and the first failed check;
- `writable`: the resource's advertised permission;
- `current_value_issue`: a separate issue with the current state, which does
  not hide valid target options or bounds;
- `enabled_by_default`: the function's initial registry setting. Maximum flow
  temperature remains disabled by default.

This is a capability assessment, not an entity-registry inventory or a physical
write test. Availability and freshness are reported separately. Discovered
resources that become eligible are added during polling without restarting HA;
new paths still need discovery. Existing user enable/disable choices remain.

Enums accept all valid advertised string codes, including subsets and new
codes. `offered_option_count` counts those codes. `advertised_known_options`
contains only recognized codes, and `unrecognized_option_count` counts other
entries without exposing their text. `requires_all_options` is always false.
`switch_supported` and `select_supported` describe the available representations;
a switch variant may also have a separate select while preserving its switch ID.

Numeric `minimum`, `maximum`, and `unit` describe this resource's contract.
`ui_step` is only a display increment. `write_step` is `null` because the observed
schema does not establish a write increment. Reference-device safety-envelope
fields were removed. Non-finite bounds are exported as `null`. These fields
never include the current setpoint.

For the hybrid control strategy and the energy prices (`/heatSources/hybrid/controlStrategy`,
`/system/energyTariff/*`) `control` has a further block `hybrid`,
without any price or the current strategy. For a price it holds `unit_class`
(`none`, `empty`, `text` for a plain reported unit or `other`), `step_size` and
`step_size_valid` as reported, and `minimum` and `maximum`. For the strategy it
holds `advertised_options` (the reported values that are plain tokens, at most
16), `advertised_option_count` and `known_strategies`. The schema number stays 48.
Since schema 50 the block also holds `gateway_update_required`: `true` for an XCU
hybrid manager on a K30/K40 with a gateway firmware older than 14.00.00,
`false` otherwise and `null` while the firmware is not known.

| Rejection reason | Meaning |
| --- | --- |
| `no_scalar_control_policy` | The function has no implemented scalar write contract. |
| `not_writable` | The resource does not advertise write permission. |
| `unsupported_resource_type` | The type does not match the function. |
| `missing_options` | No enum options were advertised. |
| `invalid_options` | The enum contract contains non-string, empty, or non-printable values. |
| `unsupported_unit` | The unit does not match the supported physical quantity. |
| `missing_bounds` | A numeric minimum or maximum is absent. |
| `non_finite_bounds` | A bound is NaN or infinite. |
| `inverted_bounds` | The minimum exceeds the maximum. |
| `implausible_bounds` | A bound lies outside −30 to 100 °C or 0 to 2,880 minutes, after unit conversion. |

State issues such as `missing_value`, `invalid_value_type`,
`current_option_not_advertised`, `non_finite_value`, or `value_out_of_bounds`
appear in `current_value_issue`, separately from metadata eligibility.

If a path is absent from `capabilities`, check `discovery → paths` to determine
whether it was attempted, failed, or was never scheduled. Controls are not
created for resources that were not discovered. Downloading this additional
evidence performs no cloud requests and includes no raw current values.

For advertised heating circuits, discovery also tries a small catalog of core
control paths even if the circuit directory is unreadable. These entries have
`source: catalog` unless PointT explicitly references them, in which case their
source is `reference`. `catalog_paths` and `catalog_paths_discovered` count them
both across discovery and within each `discovery → groups` entry. A failed
catalog probe is diagnostic evidence, not an invented resource or control.

Some controllers refuse the directory of a circuit (HTTP 403 or 406) while its
values stay readable one by one. Discovery then reads the known children of
that container directly: the children a readable sibling of the same kind
lists (for example `hc1` for `hc2`, or `hc1/switchPrograms` for
`hc2/switchPrograms`) and the children known for that kind. A directory that
answers with an empty or shorter list than a sibling of the same kind gets
the children only that sibling lists. An empty directory without such a
sibling, such as the ventilation zone of a heat pump without ventilation, is
a valid answer and is not probed. This applies to every heating circuit,
hot-water circuit, heat source, solar circuit, ventilation zone and zone the
controller advertises, also to refused directories below them, including
refused program directories (the time programs of each kind, such as
`switchPrograms/heating` and `switchPrograms/cooling` of a zone). A circuit
that is not advertised, a heat-source entry whose name is not `hsN`, or a
container answering 404, is never probed. Children of a refused directory are
read like catalog paths; children only a sibling lists are read like optional
probes. At most 256 such reads happen per discovery (at most 128 per kind of
circuit and 64 per circuit, so containers found early leave reads for the
others), within its overall budget or, once that is used up, within the
extra allowance of the start-up discovery; a 403 or 404 answer to one of them is
kept and paused like any other path. `direct_probe_containers`,
`direct_probe_paths`, `direct_probe_paths_discovered` and
`direct_probe_paths_over_limit` count them, and `direct_probes` lists each
container with its `reason` (`http_403`, `http_406`, `empty_listing` or
`missing_children`), the `reference_containers` its children came from, and
how many of its paths were scheduled, requested and discovered.

Each capability includes `polling_paused` and
`polling_pause_remaining_seconds`. These describe only a local path pause;
account-wide rate-limit backoff and the gateway circuit breaker are reported
under `runtime`. Zero does not mean a request is immediately due: the regular
polling group still determines the next read. A previously discovered resource
returning 404 is unavailable but has no local 24-hour pause. It is tried again
at its next group poll and recovers on a valid response. Pauses for repeated
403 responses, gateway timeouts, and never-successful optional fault probes
remain visible here. A 403 or 404 pause of a resource read before
(in this run, or within the 30 days of the stored inventory) lasts at most
3600 seconds; one never read keeps 24 hours. Static resources have no recurring polling group.

Known optional fault paths that have never returned a resource remain as
capability placeholders and are checked again after their 24-hour pause. They
count toward the inventory but not toward available runtime resources. Historical
failure lists are checked at startup only.

## iCom gateways

`gateways[].icom` appears only for a gateway that reports the device type
`icom`; other gateways keep their report. It contains sizes, counts, fixed
tokens and component type numbers only:

- `load_profile`: the current batch size (`bulk_size`, normally 30, at least
  10 after timeouts), `good_cycles_towards_next_step`, `bulk_size_reductions`,
  `circuit_openings_in_outage`, the breaker pauses in minutes
  (`circuit_pause_minutes`: 5, 10, 20, 30) and the `read_back_delays` of a
  write (1, 2, 3 and 4 s), see [request behavior](request-behavior.md#icom-gateways);
- `system_info_read` and `system_components`: the component type (`id`) and
  token (`token`) of each entry of `/system/info`. Serial numbers, product
  names and versions are never included in this block; the block `plant`
  shows the same rows with their versions (see [plant model](#plant-model));
- `bus`: `EMS2_0`, `EMS1_0`, `CAN`, `MODBUS`, `No_Bus`, `other` or `null`,
  read like everywhere else in the integration: a reported `can` or
  `EMS2-0` shows as `CAN` or `EMS2_0`.
  With `EMS1_0`, `CAN` or `No_Bus`, `bus_hint` is
  `bus_possibly_unsupported_reported_values_only`: the bus is possibly not
  supported by the cloud access (expected, untested), and the integration
  shows only the values the cloud reports. Otherwise `bus_hint` is `null`;
- `can_parts` (only on a CAN bus): per part of such a system
  (`outdoor_temperature`, `compressor`, `appliance_type`, `summary_alarm`,
  `extra_hot_water`, `active_program`, `program`, `holiday`) the paths read
  for it (`expected`), those the gateway answered (`read`) and did not
  (`missing`), and the entities registered for them (`entities`). Counts
  only (see [heating controls](heating-controls.md#icom-systems-on-an-ems1-or-can-bus));
- `holiday_rules`: whether the HMI800 HP Light rule applies and which heating
  circuits token 16 hides, with `status: expected_untested`
  (see [older holiday formats](legacy-holidays.md));
- `holiday_writes`: the ways of the holiday changes since the start of Home
  Assistant, without dates or values: `slots_without_delete` (slots whose
  delete resource answered HTTP 403 or 404 when they were discovered),
  `circuits_after_dates` (the gateway kept the circuits of a new holiday only
  after its dates), `delete_command_refused` (the gateway refused the delete
  command of such a slot), `empty_value_known` (the empty value of a free slot
  is known for a full calendar) and `circuits_not_confirmed` (how often the
  circuits of a new holiday stayed unconfirmed after its dates; see
  [older holiday formats](legacy-holidays.md#a-km200-with-icom-circuits-after-the-dates-and-deleting-without-a-delete-resource)).
  `last_write` traces the last holiday change since the start (`null` before
  the first): `operation` (`create`, `update`, `delete`), `stage` where it
  ended (`read`, `send`, `read_back`, `final_check`), the field names it
  planned, sent and saw confirmed (`planned_fields`, `sent_fields`,
  `confirmed_fields`; for example `hcMode`, `assignedTo`, `startStop`,
  `delete`), how the last request ended (`last_request`: `answered`,
  `no_answer`, `refused_<status>`, `rate_limited`, `failed`), the number of
  read-backs and how the last one ended (`read_back_attempts`,
  `last_read_back`: `confirmed`, `not_yet`, `other_field_changed`,
  `not_found`, `no_answer`, `unavailable`), how a deletion went
  (`delete_method`: `command` or `empty_value`), whether the circuits followed
  the dates (`circuits_after_dates`) and the `result` (`confirmed`,
  `not_confirmed`, `circuits_not_confirmed`, `changed`, `no_empty_value`,
  `refused`, `rate_limited`, `sign_in`, `not_sent`, `cancelled`,
  `failed`). It never names a date, a circuit, a value or an ID.

## Heat generator modules

`gateways[].heat_generator` (schema 47) appears for every gateway except
room controllers, iCom gateways included; a system shown from its local
readings alone has the same block in `views_without_cloud[]`. It belongs to
the [heat generator sensor](entities.md#heat-generator-models), names the
same answer the sensor shows and makes no request. If the block cannot be
worked out, it only says `error: unavailable` and the rest of the report
stays complete:

- `table_version`: the version of the model table;
- `cloud_modules` and `local_modules`: how many modules with a product name
  the current answer of the cloud (`/system/info`) and of the local access
  (`/system/basicInfo`) lists, `null` without a current answer;
- `source`: the access whose list is used (`cloud`, `local` or `null`);
  `known`: whether the table describes the product of every module;
- `conflict`: `true` while the two answers list different modules; then
  `other_source_modules` lists the modules of the other answer;
- `modules`: `role`, `product_name` and `hardware_type` of each module;
- `unmapped_modules`: the modules without a table entry for their product.
  Reporting them lets the model table grow.

In this block, only the product name and the hardware type of a module are
used. Serial numbers, tokens, versions and type numbers are never included
in it; a name field that holds a serial number of the same module, or only
digits, is left out. Type numbers, places and versions of the same rows are
in the block `plant` (see [plant model](#plant-model)).
Because product names are included, the privacy block then sets
`contains_raw_resource_values: true` with
`raw_resource_values_scope: allowlisted_technical_metadata`. The anonymized
inventory drops this block.

## Plant model

`gateways[].plant` (schema 49) appears for every heating gateway, room
controllers and iCom gateways included; a system shown from its local
readings alone has the same block in `views_without_cloud[]`. Water
softeners, air conditioners and wallboxes have none. The block makes no
request: it shows what the integration already reads and what it keeps in
its stored plant row (see [privacy and fixtures](privacy-and-fixtures.md#stored-plant-row)).
If the block cannot be worked out, it only says `error: unavailable` and the
rest of the report stays complete.

- `model_version`: the version of the rules that work the plant kind out;
  `table_version` and `table_available`: the component table in use;
- `plant_kind`: `heat_pump`, `hybrid`, `boiler`, `ventilation`, `none`
  or `null` (not known: everything behaves as before); `fuel` (`gas`,
  `oil`, `unknown` or `null`) for a boiler or a hybrid system; `cascade`
  (`true` for the system type `heatpump_cascade`, `null` without a system
  type);
- `evidence`: why, as fixed codes: `reported_system_type`,
  `reported_heat_source_type`, `reported_heat_pump_type`,
  `reported_outdoor_status` (the plant reports the type or status),
  `hybrid_manager_component` (a hybrid manager at the hybrid place, see
  `gates`), `heat_source_types_combined` (a heat pump type and a boiler type
  in the same plant), `hybrid_resources` and `hybrid_manager_signals` (the
  resources of a hybrid control or the signals of a hybrid manager are
  present), `ventilation_values` (since schema 50: a ventilation value read on
  an EMS 2 bus without a heat appliance; `inputs.ventilation_values` shows
  whether one was read), `stored` (the result rests on a value kept from an
  earlier reading);
- `conflicts`: what does not fit, as fixed codes:
  `system_type_vs_heat_source_type` (the plant kind stays `null`),
  `components_vs_outdoor_status`, `heat_pump_component_on_boiler_plant`,
  `hybrid_name_rule_only` (only the names of paths, signals or a type text
  point to a hybrid system), `hybrid_evidence_vs_outdoor_status` (a boiler
  type of the first heat source with the outdoor status `NOT_CONNECTED`:
  the hybrid evidence present does not count, the plant is a boiler),
  `cloud_local_components_differ`,
  `unknown_type_value` (a type value outside the known ones; it does not
  count) and `component_rule_skipped` (a row at the hybrid place that the
  rule does not accept, see `gates`);
- `inputs`: the reported values as safe tokens (`other` for anything else):
  `system_type`, `heat_source_types` per heat source, `heat_sources_type`,
  `heat_pump_types`, `bus`, `outdoor_status`, their `allowed_values` (at
  most 16 each), the hybrid evidence codes the integration used before
  (`hybrid_evidence`), `platform`, `gateway_class`, `gateway_firmware` and
  `restored` (the inputs taken from the stored row because the current
  readings do not have them);
- `gates.hybrid_manager_place`: the rule for a hybrid manager at the hybrid
  place 83, with its inputs: `result` (`passed`, `failed` or
  `not_applicable`), `reason`, `platform`, `gateway_firmware` and
  `firmware_minimum`, `hybrid_place_rows` (rows at place 83), `first_type`
  and `first_version` (only the first such row counts), `version_minimum`
  and `version_passed`. The rule counts on K30 and K40 gateways from firmware
  08.02.02 (K30) or 11.00.00 (K40) on, for the type 248 from version 06.01 on
  and for the type 16; other gateways show the row only;
- `components_source` and `components`: the component list shown (the
  source follows the [heat generator modules](#heat-generator-modules)). Per
  component: `id` (type number), `token` (place number), `place` (place key)
  and `place_name`, `name` (from the [component table](system-components.md)),
  `role` and `basis`, `gateway` (a row of the gateway itself), `version`,
  `hardware_type`, `product_name` and `has_product_name`,
  `sw_update_type`, `sw_ident` (software identifier) and `article_number`
  (the article number of the model, never of a single device);
- `unmapped_components`: type numbers the table does not know, with place
  and count (at most 32);
- `sources`: both lists, `cloud` and `local`, each with `current` (read in
  this run, else kept from the stored row), `rows` and `components`;
- `stored`, `restored` and `stored_age_seconds`: whether a stored plant row
  exists, whether the result rests on it, and the age of its last change;
  `changes`: how often a new reading changed the plant kind;
- `component_devices` (configuration entry diagnostics only): `enabled`
  (the option **Show components as devices**) and `count`, the number of
  component devices of this gateway;
- `probes`: the results of the last run of targeted reads (per path the
  rule, the result class and the time; at most 48), see
  [targeted reads](#targeted-reads-in-the-discovery). They are written only
  when they change.

A version, hardware type, update type, software identifier or article number
equal to a serial number of the same row is left out, as is a name field
that holds a serial number or only digits. A version, hardware type, update
type, software identifier or article number with a control or other
unprintable character is dropped as a whole, and so is a version longer than
64 characters (never shown cut). Serial numbers (`No`, `ProductSerialNumber`,
`ModuleSerialNumber`), `ProductUuid`, gateway IDs and entry IDs are never
part of the block. Because versions and type values are included, the
privacy block then sets `contains_raw_resource_values: true` with
`raw_resource_values_scope: allowlisted_technical_metadata`. The anonymized
inventory keeps only `plant_kind` of this block. The machine-readable form
of the block is [`schemas/diagnostics-plant.v1.json`](schemas/diagnostics-plant.v1.json).

## RRC program selection

`gateways[].rrc_programs` explains for the zones of an RRC room controller,
such as the TC100.2, why the heating schedule selection is offered or not.
It was added with schema 44. The section contains counts
and fixed codes only, never program names or current values:

- `program_selections`: zones with a selected program (`clockProgram`);
- `program_selections_offered`: how many of them offer the selection;
- `program_list`: the state of the controller's program list
  (`/programs/list`): `current` when the last read is fresh, `not_current`
  when it is known but its last read failed or is outdated, and `missing`
  when it has not been found yet;
- `program_list_issue`: why the program list supplies no programs (`type`,
  `value` or `ids`, see below), or `null` when it is valid or missing;
- `program_count`: the number of programs in the list, 0 if it is unusable;
- `program_names_readable`: how many of them have a readable name;
- `program_management_issue`: why heating schedules are not created,
  renamed, copied or deleted (`program_list_missing`,
  `program_list_invalid`, `program_list_empty`, `name_missing`,
  `name_not_writable`), or `null` when the program list is current and the
  controller reports every program name as writable; never a name;
- `zones`: one entry per zone with its `path`, `selection` and `used`. `used`
  is the flag the controller sets for the zone's program; it is `false` in
  manual mode, and the selection is offered all the same.

`selection` is `offered` or the first reason that applies:

| Code | Meaning |
| --- | --- |
| `reading_invalid` | The zone reports no usable program number. |
| `selection_not_writable` | The controller does not allow changing the program. |
| `program_list_missing` | The program list has not been read yet. |
| `program_list_invalid_type` | The program list has an unexpected resource type. |
| `program_list_invalid_value` | The program list has no list value, or more than 128 entries. |
| `program_list_invalid_ids` | An entry has no valid, unique program number from 0 to 9999. |
| `program_list_empty` | The program list is valid but contains no programs. |

`schedules` counts the week and day programs (`week`, `day`): `count`,
`readable` (the integration understands the form), `editable`, `issues`,
how often each reason below occurs, and `point_shapes`, how many programs
have switch points of each form. A form names the keys of a point and the
types of their values, never a value, for example
`dict{Th:float,d:str,name:int,t:int}`; a key that does not look like a plain
name shows as `?`, more than four forms in one program end with `more`, and
at most eight forms are listed. Each program's capability entry adds
`rrc_contract.schedule_issues`, its reasons in a fixed order. A program
without a reason can be edited; the form is never changed on a guess.

| Code | Meaning |
| --- | --- |
| `type_unexpected` | The resource type is not `weekProgram` (a day may also be `dayProgram`). |
| `not_available` | The controller marks the program as not used or not available. |
| `has_references`, `has_values`, `no_value`, `not_a_list` | The program has no list of switch points. |
| `too_many_points` | More than 512 switch points. |
| `point_not_object` | A switch point is not an object. |
| `day_missing_d` | A switch point of a week program has no day (`d`); a day program may leave it out. |
| `day_invalid` | A switch point names no known day. |
| `day_mismatch` | A point of a day program names another day. |
| `minute_invalid` | The time (`t`) is no whole minute of the day. |
| `temperature_invalid` | The temperature (`Th`) is no number from 0 to 30 °C. |
| `not_writable` | Read-only: the controller does not allow changing the program. |
| `unknown_fields` | Read-only: the program carries fields the integration does not know. |
| `extra_key` | Read-only: a switch point has a key besides `d`, `t`, `Th` and `name`. |
| `optional_key_type` | Read-only: a switch point has `name`, but not as a whole number. |
| `unsorted` | Read-only: the points of a day are not in ascending time order. |
| `off_grid_minute` | Read-only: a time is not on the 5-minute grid. |
| `temperature_range` | Read-only: a temperature is outside 5 to 30 °C. |
| `temperature_grid` | Read-only: a temperature is not on the 0.5 °C grid. |

The codes up to `temperature_invalid` mean the form is not read. The check
stops at the first of them, so only that one is named, after the read-only
reasons found until then. A read-only code keeps the program readable but
not editable; all of them are named.

If zones select a program but the program list has not been found, the
integration searches for it again on its own, at most seven times within a
day (see `discovery_recovery`). The names of the programs are shown by the
`program_names` and `program_name` attributes of the selection; diagnostics
only count them.

## RRC room controller profile

`gateways[].rrc_profile` describes a room controller of the RRC 2.0 platform.
It contains counts, fixed codes and the firmware version only, never names,
device identifiers or radio keys. On other gateways it contains only
`profile: null` and the two access fields.

- `profile`: `rrc2`, and `evidence`: what showed it (`device_type`,
  `product_type`, `zones`);
- `confirmation`: the confirmation of the room controller functions as a
  whole, the same as `rrc_features.confirmation` (`partly_confirmed` while
  some functions are confirmed on a real controller), with `confirmed_on`
  (`tc100_2`, otherwise `null`); `physical_device_verified` stays `false`,
  because the diagnostics cannot tell which controller model this is. A
  confirmation on a TC100.2 does not confirm a CT200;
- `local_access`: `not_available`, as these controllers have none;
- `product_type`: `RRC 2.0`, `other` or `null`; `firmware`: the controller's
  firmware version;
- `zone_count`, `program_count`, `device_count`, `device_types` (count per
  reported type), `devices_with_low_battery`, `device_fields_missing` (how
  many listed devices sent no usable type, zone, battery or signal) and
  `device_firmware_read`;
- `device_list`: `current`, `not_current` or `missing`, and
  `device_list_issue` as for the program list;
- `forbidden_paths` and `access_reason`. A controller refuses some advertised
  paths as a matter of course (a TC100.2 about 35); that is
  `some_paths_forbidden`. `scope_or_permission_denied` means that the
  request as a whole, the zones or every read was refused: the sign-in may
  lack the rights for this controller. `precondition_required` means that
  nothing was discovered and the cloud answered the data with HTTP 428 (see
  [Cloud data access](#cloud-data-access)).

`gateways[].discovery` also reports `rrc_evidence`, `forbidden_paths`,
`access_reason` and `paths_not_read`, the number of scheduled paths that were
deliberately not read: `never_read_private` (keys and personal data),
`outside_rrc_device_scope` (device parts a room controller does not need)
and `rrc_5xx_assumed_missing` (probes answered with HTTP 500). The device
profile is `rrc2` for these controllers. On a zone controller with radio
room devices, `identical_device_refused` counts device leaves left out
because the cloud refused the same leaf on an identical device.

## RRC room controller functions

`gateways[].rrc_features` appears only for a room controller of the RRC 2.0
platform; other gateways keep their report. It contains counts, fixed codes
and metadata flags only, never values, names, dates, zone or device numbers.
It was added with schema 44. The functions are described in
[room controllers](room-controllers.md).

- `confirmation`: `partly_confirmed` while some functions are confirmed on a
  real controller. Each entry of `contracts` has its own `confirmation`:
  `partly_confirmed` with `confirmed_functions` (fixed tokens such as
  `temporary_setpoint`, `away_mode` or `operation_mode`) and
  `confirmed_on` (`tc100_2`) for a group with confirmed functions,
  otherwise `unconfirmed`. A function not named there is expected,
  untested. The group `extras` (automatic absence, notification light and
  further readings) is always `unconfirmed`;
- `read_back_delays`: the read-back after a change, `[1, 2, 4, 8]` seconds;
- `awaiting_late_confirmation`: changes sent but not confirmed yet that a
  later regular reading may still confirm;
- `energy_history`: the state of the energy history import, for example
  `waiting`, `mode` (`date` or `entry` requests), `reason` (for example
  `history_change_outside_window`, `offset_invalid` (the correction factor
  of the boiler values cannot be applied), `gas_unit_open` (the gas unit
  was never read, answered with a server error and the gas price of the
  energy view depends on it; the cycle read no day and asks again, at most
  for a day),
  `heat_source_type_unavailable`, while days with the older keys wait for
  the plant type, or `legacy_keys_ambiguous`, when the plant type could not
  be read for 24 hours and the older keys were left out; after a cycle
  without an error that still has nothing to import: `no_records`, when no
  answer held a valid daily record, `no_completed_days`, when the records
  were only of the running day, or
  `all_series_empty`, when every value of the imported days was zero),
  `records_seen` (the valid daily records in the answers, a record read
  again counts again; a count, no value),
  `heat_source_type_unreadable_seconds` (how long the plant type has been
  answered with a server error, a duration, no date) and
  `heat_source_type_failed_cycles`, `cycles`,
  `last_cycle_requests`, `imported_days`, `days_behind`, the imported
  `statistics`, `gas_unit_confirmed` (the gas unit reads kWh),
  `gas_unit` (the selected gas unit as a token: `kwh`, `m3`, `l`,
  `mbtu` or `other`, never the controller's text), `first_fill_complete`,
  `oldest_day_age_days` (a number of days, no date), `reload` (the second
  reading of the whole history: `done`, `running`, `reason` `history` or
  `offset`, `days_read`, `completed`), `offset_applied_percent`,
  `offset_invalid`, `costs` (the cost `statistics`, the `price_groups`
  in use, `currency_source` `controller` or `home_assistant`, `reason`
  `price_missing`; never a price), `hourly_days`,
  `hourly_pages_last_cycle`, `hourly_mismatch_days`, `hourly_reason`
  (`hourly_mismatch` while a day's hours do not add up to its daily value),
  `hourly_refused` and
  `next_cycle_in_seconds`;
- `contracts`: one entry per function group, each with `writes`:
  `writes_sent`, `writes_confirmed`, `writes_unconfirmed`, `late_confirmed`,
  `writes_rejected`, `awaiting_late_confirmation` and `rejection_reasons`
  (fixed message keys). `core` counts the zone mode, manual setpoint and
  program changes.

| Entry | Counts |
| --- | --- |
| `zone` | `zones`, `override_paths`, `overrides_active` (only zones in the schedule mode, where a temporary setpoint acts), `next_setpoint_none`, `status_unknown`, `window_status_unknown`, `window_detection_paths` |
| `absence` | `events` (`lists`, `lists_readable`, `events_away`, `events_weekday`, `entries_skipped`, `write_issue`), `boost` (`writable`, `missing` or why it cannot be written), the boost limits and, for each, why there are none (`boost_temperature_limits_issue`, `boost_duration_limits_issue`: `missing`, `type`, `flags`, `unit`, `range`, `step` or `null`); the last such reason seen in a fresh reading since Home Assistant started, also after it went away, and how many seconds ago it was last seen (`boost_temperature_limits_last_issue`, `boost_temperature_limits_last_issue_age_s`, and the same for the duration; `missing` is not kept) |
| `dhw` | hot water circuits, offered options, extra hot water states, time types, programs and unknown levels |
| `circuit` | `circuits` and per setting `present`, `writable`, `unavailable`, `with_limits` (and `offered_modes` for the season mode) |
| `system` | no counts of its own, only `confirmation` and `writes` |
| `devices` | `device_settings_read`, `leaves`, `settings_not_offered`, `valve_status_shapes`, `valves_with_problem`, `unknown_valve_states`, `window_sensitivity_levels` |
| `hybrid_low_noise` | `low_noise`: `present`, `shape` (`ok`, `other_mode`, `missing`, `no_list`, `empty_list`, `no_object`, `no_mode` or `no_whole_duration`) and `writable` (since schema 50; see [heating controls](heating-controls.md#hybrid-systems-on-a-room-controller-low-noise-mode)) |

## Fault parser status

`faults.parser_status` describes the last actual parsing attempt for a current
notification resource. `not_run` means none has been parsed since startup;
`empty` means the last attempt found a valid empty list; `ok` means it found
valid notifications; and `partial` means invalid entries were encountered.
Unrelated temperature, energy, or settings reads preserve this result.

`resource_results` holds the last result of each fault source by its masked
path. Since schema 51, when several sources share one masked path (the
error lists of several radio devices, `/devices/{device}/errors`), it holds
the number of each result instead, for example `{"403": 1, "success": 2}`.

This field is not a connectivity or current-health indicator. A subsequent
failed request remains visible in `resource_results` and the existing fault
availability handling, even when the last parser result was `empty`. Unrelated
reads do not advance `last_successful_update` or confirm a fault resolution.
These fault-parser fields retain their existing meanings in schema 15.

`/heatSources/{hs}/activefailure` and `failurelist` are probed only for heat
sources found during discovery. A 404 or 403 counts as "not supported": that
path pauses for 24 hours, a source read before (in this run or within the 30
days of the stored inventory) for at most an hour (counted in the
gateway `runtime` as `negative_pauses_active`), and a 403 or 404 never clears a known fault by
itself; a source that was read once and then keeps answering 403 or 404 for
a day is no longer required (see
[faults](faults.md#fault-sources-that-no-longer-exist)).

## Supplementary startup data

See [Request behavior and recovery](request-behavior.md) for the complete path
list, successful-once definition, timing, safety limits and entity lifecycle.

`startup_data` reports deferred reads separately from functional `discovery`.
Each path includes its advertised/registered origin, status, logical attempts,
actual attempt/success times, and seconds until the earliest retry. Actual HTTP
attempts are counted under `request_metrics.requests_by_type.startup_metadata`.
An access-token refresh can cause two HTTP attempts for one logical batch.
`omitted` records the unused license endpoint without counting a request or
failure. `budget_wait` means a read was not sent before the shared deadline.

Successful reviewed metadata is retained in memory for the current integration
load. Temporary failures retry after 60, 120, 300, 900, then 1800 seconds between
failures, using the next ordinary coordinator wake-up. Delays remain at 1800
seconds for further transient failures. Rate-limit pauses take precedence.
Advertised or previously registered metadata sensors with 403/404/406 retry
after 1800 seconds. Unsupported diagnostic-only paths and unconfirmed optional
probes with these local errors do not repeat continuously.

Existing metadata sensors remain unavailable while pending. Recovery restores
the same sensor or creates a newly discovered supported sensor. A diagnostic
download and debug logging do not trigger additional requests.

`technical_metadata` contains only reviewed technical values: known product
labels such as MX400, recognized manufacturer names, strictly numeric dotted
firmware/hardware versions, and a validated installed circuit count. Unknown
product text, network identifiers, device timestamps and personal names are
not exported. Whenever such technical values are present, the privacy block
truthfully sets `contains_raw_resource_values: true` and
`raw_resource_values_scope: allowlisted_technical_metadata`. Measurements,
current settings, credentials and stable identifiers remain excluded. The
anonymized inventory exporter drops this entire section.

## Write traces

`write_traces` (schema 53) traces every change of a gateway since the start of
Home Assistant, like `holiday_writes.last_write` traces a holiday change of an
iCom gateway. Wallboxes (`wallboxes[]`), air conditioners on a PointT gateway
(`pointt_air_conditioners[]`) and the devices of the additional cloud
(`bacon`, one block per account) keep the same trace of their own changes
(see below). `total` counts the changes, `recent` keeps the last 10, the
latest last. Each entry has:

- `kind`: `setting` (a control such as a setpoint or a mode), `operation` (a
  structured change: a program selection, a program or circuit name, an
  event, the gateway clock, a room controller or CAN bus setting),
  `holiday`, `switch_program` (a weekly program), `read_live` (the fresh
  readings of a change made of several writes) or `other`;
- `path`: the masked path it concerns (`/holidayMode` for a holiday of the
  holiday list, `null` for a live read of several readings), `route` (`cloud` or `local` for the iCom
  local access), `started` (UTC, to the second) and `seconds`;
- `steps`: the cloud requests in order, at most 40 (`steps_dropped` counts
  the rest): `phase` (`check` before the first write, `send`, `read_back`
  after it), `type` (`read`, `bulk`, `write`), `method`, the masked
  `path` (none for a bulk read, which gives its `bulk_size`), the HTTP
  `status` (`null` without an answer), the `outcome` as in the request
  metrics (`success`, `timeout`, `resource_error`, `rate_limited`, …),
  `ms` and `attempt`. The local access of an iCom gateway lists its
  requests the same way (`method` `GET` or `POST`, the gateway's status);
  the local access of a K30/K40 only reads and lists nothing here;
- `requests`, `writes`, `read_backs` and `sent` (a request that may change
  the gateway went out);
- `result`: `confirmed`, `nothing_sent` (the gateway already showed the
  change), `read` (a live read), `not_confirmed`, `deadline` (stopped at the
  deadline of the change), `refused`, `not_sent` (refused before sending),
  `busy`, `cancelled` or `failed`, and `error`, the name of the error
  class (for example `WriteValidationError` or `RateLimited`), never its text;
- `late_check` (only on a `setting` that was sent but not confirmed): how the
  wait for a late confirmation ended. Such a setting is read again about 5,
  15 and 30 seconds after the change: `late_confirmed` (a reading showed the
  new value), `unchanged` (the last of these readings still showed another
  value) or `not_read` (no reading within a minute). Missing while it waits
  or when a later change of the setting ended the wait.

`write_confirmations` counts these waits of the gateway: `awaiting` (waiting
now), `read_delays` (the reads in seconds after the change) and
`late_confirmed`, `unchanged` and `not_read` since the entry was loaded. A
setting counted `unchanged` whose new value a later reading shows counts as
`late_confirmed` instead, and its `late_check` says so.

A trace never names a value, a date, a name, a gateway or another identifier;
it is kept in memory only.

The other devices use the same form:

- a wallbox: `kind` `command` (start, pause, charging limit, boost and the
  charging mode below software 4.0.0) or `setting`; `path` the cp0 command
  or setting (`/rest/v1/cp0/cmd/pause`, `/rest/v1/cp0/conf/locked`, …,
  `null` for a charging mode change of several steps). `result` may also be
  `incomplete` (a charging mode change stopped after a confirmed step, or its
  charging current was not set again after it), and
  a refusal of the wallbox (HTTP 4xx) is `refused`;
- an air conditioner on a PointT gateway: `kind` `setting` or
  `switch_program`; a program is named `/airConditioning/switchPrograms/{program}`,
  never by its number;
- a device of the additional cloud: it answers over MQTT, not HTTP, so
  `status` stays `null` and `method` is `PUBLISH` (a message sent) or
  `REPORT` (the wait for the report of the unit that confirms the
  command); `path` is the kind of message (`shadows/state/get`,
  `shadows/state/update`, `shadows/state`), never a topic with account or
  device. The phases are `check` (the state read before), `send` (the
  command), `read_back` (the report, a clarifying read) and `withdraw` (an
  own open request taken back; type `withdraw`). A step's `outcome` is
  `success`, `sent` (a read whose answer is not awaited), `no_ack` (the
  command went out without an acknowledgement), `timeout`, `rejected`,
  `unavailable`, `connection`, `not_confirmed` (the report did not
  confirm the command for another reason), `busy`, `cancelled` or
  `error`. `kind` is
  `setting` or `command` (a command button such as a filter reset), `path`
  is `null`, and each entry adds `device` (`air_conditioner`,
  `dehumidifier`, `air_purifier`, `water_heater`, `water_softener` or
  `other`), `fields` (the names of the fields of the command, at most 10,
  never their values) and `reason` (the error category, for example
  `busy`, `device_unavailable` or `command_unconfirmed`). Messages a stop of
  Home Assistant or a periodic read sends are not part of a trace.

## Request metrics

Metrics are stored in memory only and reset when Home Assistant restarts. They
cover:

- actual HTTP attempts grouped by category and method;
- HTTP status classes such as `2xx`, `4xx`, and `5xx`;
- outcomes such as success, timeout, rate limiting, and protocol errors;
- retries and bounded single-request fallbacks;
- batch count and maximum batch size;
- successful and failed items within batch responses, including a separate
  count for HTTP-successful items whose payload could not be parsed;
- separate status-class counts for the PointT `serverStatus` and the inner
  gateway response, so a bulk frontend failure can be distinguished from a
  gateway-side failure without recording paths or response values;
- bounded individual fallback requests grouped by privacy-safe reason, such as
  malformed payload, bulk-server 5xx, or gateway 5xx;
- latest, average, and maximum request duration;
- rolling request totals and successful response times for the last 60 minutes;
- up to 250 recent HTTP attempts from the last 60 minutes, including request
  type, method, HTTP status, outcome, duration, attempt number, retry flag,
  bulk size, and fallback reason;
- for successful bulk envelopes, separate aggregated `serverStatus` and inner
  gateway-status counts;
- coordinator poll count, failures, and duration;
- detected decreases in cumulative energy counters.

### Discovery details

Every gateway report contains a `discovery` section. It records how many paths
were scheduled, requested, and discovered; how many were advertised references
or optional probes; and the success or failure counts for individual fallbacks.
The `groups` section aggregates these counters for each logical circuit or
subsystem, while `paths` shows the bulk result, fallback reason, fallback result,
and final discovery state, including paths left `not_attempted` at a safety
bound. `paths_failed` counts requested paths without a recovered resource.

`attempts_scope: logical_resource_reads` distinguishes this work from actual
HTTP traffic. `bulk_calls` counts logical calls containing up to 30 paths;
`paths_requested` counts distinct paths included in those calls, and
`fallback_attempts` counts logical individual reads. A transport retry does not
increase these discovery counters. Actual HTTP attempts and retries remain in
the account-wide `request_metrics`; a batch shared by two circuits must not be
counted twice as cloud traffic.

`partial_publications` counts how often a first discovery (a gateway without a
stored inventory) showed what it had found so far while it was still running:
after about 60 seconds, once the kind of plant is decided and a block of reads
has been answered. It is 0 for a start with a stored inventory, for later
discoveries and for a cloud that answers quickly.

`completed` is false when discovery stops for a resource or depth limit,
authentication failure, rate limit, or request-wide transport error.
`stop_reason` names the cause, including `resource_limit`, `depth_limit`,
`authentication_error`, `rate_limited`, `timeout`, and `service_unavailable`.
Individual resource failures remain visible without stopping later circuits.

A request-wide transport error is a timeout or network failure without any
answer, or an HTTP 5xx answer to a whole bulk call. An HTTP status answer to
one individual fallback read, for example 504 or 409, concerns only that path,
as in the regular poll: its `fallback_result` shows `http_504` or `http_409`,
and discovery goes on with the other paths. Only three individual fallback
reads in a row that answer HTTP 5xx, without any working answer in between,
end the discovery with `service_unavailable`; this bounds the extra reads when
the cloud itself fails. A bulk answer that contains resources ends such a
series as well.

Canonical circuit identifiers such as `hc2`, `dhw1`, and `hs1` remain visible
because they are necessary to distinguish missing resources on multi-circuit
installations. Arbitrary device IDs and unrecognized dynamic identifiers are
replaced with placeholders. Credentials, gateway IDs, request URLs, payloads,
and resource values remain excluded. Opening diagnostics causes no cloud calls.

URLs, resource paths, gateway IDs, payloads, and response values are not stored
in `request_metrics`. The recent-request log is memory-only, bounded, and cleared
when Home Assistant restarts. Its sequence number and age are local diagnostic
values, not cloud identifiers or wall-clock timestamps.

### Targeted reads in the discovery

The `discovery` section also shows how the discovery used the component list
and the reported values (see [request behavior](request-behavior.md#targeted-reads)).
These fields are separate from the `plant` block:

- `system_info_bulk`: the batch (1 = first) in which `/system/info` was
  requested; `duration_seconds`: how long the discovery took.
- `listing_refs`: per container (`heatingCircuits`, `dhwCircuits`,
  `heatSources`, `solarCircuits`, `ventilation`, `pool`) the circuits it
  lists, for example `["hc1", "hc2"]`, or how its read failed (`http_403`,
  `http_404`); a container that was not read is missing. This tells "the
  gateway does not offer it" from "not read".
- `area_check` (display only, nothing follows from it): `components` (rows
  of the component list), per component at place 17, 42, 48, 81 or 83 its
  `token`, `id`, `place`, the `area` that place stands for and whether it
  was `found`; `remote_places` (components at places 56 to 59) and
  `heating_circuits_listed`.
- `module_probes`: `active` and `inactive_reason` (`icom`,
  `room_controller`, `water_softener`, `search_for_missing_parts`, `error`),
  `limit` (48), `planned`, `over_limit`, `never_read`; per rule (`R1` to
  `R6`) in `rules` its `area`, the `evidence` (`outdoor_status_connected`,
  `tok83_id248`, `tok83_id16`, `tok17`, `tok48`, `tok81`,
  `no_hot_water_circuit_listed`, `system_type_cascade:<N>`, since schema 50
  with more than six circuits also `capped_at:6`),
  `planned`, `found`, `results` (count per result class) and
  `over_limit`; `conflicts` (`outdoor_status_not_connected`: a hybrid hint
  that the outdoor status contradicts, nothing read); `stopped` (why the
  targeted reads ended early, for example `rate_limited`, `timeout`,
  `service_unavailable` or `resource_limit`; the discovery itself stays
  complete); `results` with `path`, `rule` and `result` (`ok`, `404`,
  `403`, `5xx`, `429`, `skipped` for not read, `other` for 428, a timeout
  or an unusable answer); `restored: false`.
- Before a discovery ran since the start (a start from the inventory),
  `module_probes` shows the last run kept in the stored plant row:
  `restored: true` and `results` with `seconds_ago` instead of the time.
  Without such a run it is `null`.
- A path planned beyond the limit has the read policy `module_probe_limit`
  and is counted in `paths_not_read`.

### Simple overview

`request_metrics` contains immediately understandable totals:

- `observation_seconds`: time since the integration started;
- `requests_total`: cloud requests that were actually made;
- `requests_successful` and `requests_failed`: successful and failed cloud
  requests;
- `success_rate_percent`: request success rate;
- `requests_per_hour`: projected hourly cloud load. This is calculated only
  after an observation period of 60 seconds;
- `rate_limit_events`: number of limits reported by PointT.

`polls_total` in a gateway's `runtime` counts update cycles of that gateway's
coordinator. `requests_per_hour` counts every cloud HTTP request since start
(discovery, start-up data, writes, retries, fallbacks), projected to one hour,
and appears after 60 seconds. One poll can send several requests or none, so
the two do not match.

`rolling_60_minutes` contains the same operational view for the current and
previous 59 clock-minute buckets. It includes exact outer HTTP status counts,
request types (`bulk`, `single`, `fallback`, or `write`), retry and fallback
counts, and latency statistics. Failed requests are counted as requests but do
not distort the successful-response-time average or percentile.

`recent_requests` contains the most recent individual attempts. A retry is a
separate attempt, as is a single-resource fallback after a bulk failure. One
bulk call remains one HTTP attempt regardless of the number of resources in
it; `bulk_size` and the item-result counters show that logical work separately.
This distinction is useful when PointT returns HTTP 200 for the bulk envelope
but an inner gateway reports a 5xx status.

Write requests and single-resource reads carry a `path_category` in
`recent_requests`: only the first segment of the resource path (for example
`heatingCircuits` or `dhwCircuits`), never a circuit number, schedule letter,
gateway or other identifier. `writes_by_path_category` and
`resource_errors_by_path_category` (single reads answered with 403, 404 or 406)
count the same categories over the whole observation, so a failed or written
resource group can be attributed even after `recent_requests` has rolled over.

### Optional diagnostic entities

Three diagnostic sensors are created disabled by default. They expose the total
PointT request count, the request count over the last hour and the response time
over the last hour.

Enable them under **Settings → Devices & services → Entities** when continuous
monitoring is useful. The response-time sensor is the average of successful
attempts; its attributes include the sample count, approximate p95, maximum,
and latest attempt duration. The p95 is the upper bound of its histogram bucket
(up to the 60-second read timeout), never above the measured maximum. The request sensors expose bounded aggregate
attributes for success, failures, request types, HTTP statuses, retries,
fallbacks, and rate limits.

The entities belong to the integration entry rather than to one heating
device, because one account may contain multiple gateways. Enabling them does
not change polling and does not create any additional PointT request.

### Counters per capability

Every entry under `gateways → capabilities` contains a `calls` section, for
example:

```json
{
  "name": "Outdoor temperature",
  "calls": {
    "attempts_total": 120,
    "successful": 119,
    "failed": 1,
    "success_rate_percent": 99.2,
    "results": {
      "success": 119,
      "timeout": 1
    },
    "last_result": "success"
  }
}
```

A call in this section is one attempt to read that capability within a batch.
One HTTP request can contain up to 30 capability reads, so the total number of
real cloud requests is reported separately under `request_metrics`.

Possible outcomes include `success`, `not_found`, `forbidden`, `timeout`,
`rate_limited`, `service_unavailable`, `authentication_error`,
`malformed` and `request_failed`. Intentionally paused or not-yet-due
capabilities are not counted as failed reads.

Since schema 51 an answer the integration could not read (HTTP 200 with
data that is no valid reading, or a reading the bulk answer left out) counts
as `malformed`, never as `success`, as in the discovery. For data that
could not be read, the capability's `last_error_category` is `malformed`
instead of `http_200`. Such a reading still ends at once, as before. The gateway status
shows a cycle of such answers as a failed request (`request_failed`).

The counters are derived from normal polling. Opening diagnostics does not
make another cloud request. All counters restart at zero after Home Assistant
restarts.

`energy_counter_resets_detected` increases when an individual part of a
PointT energy collection becomes smaller than its previously confirmed value,
compared in kWh, so a change of the reported unit is no reset. It contains
neither the old nor the new measurement and exists only to make resets after
firmware updates, device replacement, or manual resets visible. The produced
heat (`outputProduced`) is a net total that falls while the heat pump
defrosts; its decreases are counted apart in
`produced_heat_decreases_detected`.

<a id="capability-display-codes"></a>
`display` and `device_code` (since schema 53) appear in the
capability entries of an iCom gateway read in full through its local access
(cloud access switched off, or no cloud account): why the entity of the
current answer shows no value, or `shown`, by the same rules and codes as
`display` of `local_supplements` (see [iCom local access](#icom-local-access)),
and for `error_marker` the name of the error entry of the state list (such as
`open` for a sensor that is not connected); `null` without a current answer
(not available, or not confirmed by the last read).
Never the value.

`humidity_reading` appears only in the capability entries of the
measured humidity paths of zones, radio devices and heating circuits: `valid`,
`error_marker` (the value is a declared error marker), `implausible` (zero or less,
or above 100), `not_numeric` or `missing`. It names the kind of the
current reading and never contains the value. A humidity sensor first created
with `error_marker` or `implausible` is created disabled.

`rate_limit_events` counts the rate limits the cloud reported to this gateway
since the start, `rate_limit_events_last_24h` those within the last 24 hours,
which decide the repair. A request that the running pause of the cloud access
held back before it was sent is no event.

`supported_without_value_count` identifies capabilities that returned a valid,
supported scalar schema but no current value. Each affected capability also
contains `supported_without_value: true`. This distinction is useful for
optional and hybrid equipment: it is different from an unsupported resource
or a failed request.

`metadata_not_reported` appears on a capability only when its answer had
metadata of the wrong type, for example a `minValue` as text or a
`writeable` of `"true"`. It lists the field names (`minValue`,
`maxValue`, `unitOfMeasure`, `writeable`, `allowedValues`) that were
read as not reported, never their content. The value itself is kept; such a
resource is not writable (see [validity of readings](reading-validity.md#reported-forms-read-tolerantly)).

`unknown_enum_values_detected` counts distinct enum values that appeared only
after an entity had been created and were not part of its declared options.
The entity reports `unknown` instead of passing an invalid state to Home
Assistant. The actual manufacturer value is deliberately excluded from logs
and diagnostics.

## Cloud data access

`cloud_data_access` is a list at the top level of the report with one entry
per gateway that has something to report: a refusal of its data with HTTP 428
("precondition required") or 423 ("locked", the device password was
changed), failed bulk items, or password flags. Gateways of
other kinds and gateways without anything to report are left out. The entries
are numbered (`gateway`) by their order in the report, without the gateway ID.

- `precondition`: `active` (the last answered request ended in a refusal),
  `status` (`428` or `423` while active, otherwise `null`; since schema 50),
  `refusals_in_a_row` and `next_request_in_seconds`. After a refusal the
  integration asks again after 5, 15 and 30 minutes and then once an hour;
  an answer with data ends it, as does reloading the integration. A
  repair notice stays as long as it is active. See
  [the cloud returns no data for a gateway](setup.md#the-cloud-returns-no-data-for-a-gateway-http-428).
- `bulk_item_errors`: `status_counts` (how many items of each HTTP status
  failed, since the integration was loaded; routine refusals with 403, 404
  and 406 are counted too) and `recent`, the latest ten failures, oldest
  first. Each entry has `status`, `path` (a path template without
  identifiers), `error` (the error class), `count` (how often the same
  failure came again), `last_seen` and `details`. `details` holds only the
  fields `code`, `description`, `details`, `errorId` and `message` of the
  failed item, if it carried any. `code` and `errorId` become `other` when
  they hold a number of six or more digits (such as a gateway ID), a long
  hexadecimal run, a network address or a long run without separators;
  codes such as `HTTP_404_NOT_FOUND` stay. The text
  fields lose e-mail addresses, MAC, IPv4 and IPv6 addresses, identifiers
  with digits and long opaque runs (each shown as `[redacted]`) and are cut
  at 120 characters. The error description of the sign-in service in the
  sign-in history follows the same rule. Items with a routine refusal (403, 404, 406) appear in
  `recent` only if they carried such fields. The same fields are written to
  the debug log.
- `gateway_list`: `user_password_set` and `gateway_password_set`, whether the
  gateway list of the cloud reports the fields `userPassword` and
  `gatewayPassword` as set (`true`, `false`, or `null` if the list does not
  report the field or the gateway was not read from the list). Only this
  flag is kept, never a value. An iCom gateway whose
  flag `user_password_set` is not `true` gets the 428 notice that names the
  personal password of the pairing.
- `leaf_probe` (since schema 51, only after it ran): when the cloud
  refuses every root of the discovery of an iCom gateway with 428, the
  integration reads 15 single readings of the system (outdoor, supply and
  return temperature, pressure, the first heating and hot water circuit) once
  in one bulk request. `attempts`, `failure` (the category of a probe
  without an answer, otherwise `null`), `status_counts` (HTTP status of
  each reading of the last probe), `answered_paths` (the readings that
  answered with data) and `readings_used` (they were used as the readings
  of the gateway). While they are in use, the integration reads the main
  paths (`/gateway`, `/system`, `/heatingCircuits`, `/dhwCircuits`,
  `/heatSources`) again once an hour in one bulk request; when one answers
  with data (a main path that lists nothing counts as `no_data`), the full
  discovery runs in the same cycle and keeps the single
  readings it does not report. `reading_single_readings` (the gateway runs
  on the single readings now), `root_checks` (checks so far),
  `root_check_result` (`answered`, `http_428`, `http_423`, `no_data` or
  the category of a check without an answer such as `timeout` or
  `rate_limited`) and `next_root_check_in_seconds` (`null` when no check is
  planned).

## iCom local access

An iCom gateway's local access (see [iCom local access](icom-local-access.md))
reports under `connections[].local[]` like the other local accesses, with the
schema unchanged. Counts, ages and fixed codes only:

- `identity_method`: how the gateway is recognised, `uuid` (its own ID equals the
  cloud's gateway ID), `values` (it reports no usable ID or another one, so values
  it shares with the cloud were compared at setup and one stored reading is
  checked again) or `unverified` (too few values agreed and none contradicted:
  the access reads without an identity check);
- `setup_check`: the setup's identity check: `uuid` (what `/gateway/uuid`
  answered: `kind` `not_offered`, `none`, `empty`, `minus_one`,
  `placeholder`, `number`, `text` or `other`, with `length` and `chars`
  (`digits`, `hex` or `other`); never a character of the ID),
  `uuid_matches_cloud`, `values_verdict` (`confirmed`, `insufficient` or
  `contradiction`), `values_matching`, `values_read` and `method`. The same is
  written to the debug log;
- `identity_check`: the last identity check while running, in the same form.
  For an access set up by its own ID that later reports no usable ID or another
  one, and for one recognised by values whose stored version reading no longer
  matches (`fingerprint_matches` `false`, or `null` when the path is not
  offered), the values decide as at setup: `method` `values` or `unverified`
  reads on, `null` (a clear contradiction) pauses with the reason
  `identity_contradiction`. `fingerprint_updated` `true`: the values confirmed
  the gateway with another version reading, which is stored from then on (the
  access starts once more with it);
- `private_password`: `variant`, the form of the typed private password that
  fitted at setup (`exact`, or `trimmed` when only the form without spaces at
  its start and end fitted), and `reset_detected`, whether the last answer that
  could not be decrypted fits an empty private password (the gateway's private
  password was reset; checked offline with that answer). Never a password or key;
- `protocol` `icom`, `condition`, `identity_confirmed`, `problem` (a fixed code such as
  `auth_required` or `local_identity_conflict`) and `condition_changes` (the last 20
  changes with time and reason);
- `request_metrics`: `requests`, `answered` and `last_duration_ms`; `failures_by_class`:
  failed requests by `request_timeout`, `connection_failed`, `undecryptable`,
  `invalid_response`, `not_found`, `forbidden`, `service_unavailable`,
  `http_error`, `empty_answer` and `unusable_answer` (the last three fail
  only their path);
- `pauses`: `in_a_row` (the current series), `total`, `remaining_seconds` and
  the `reason` (`connection`, `rate_limited`, `identity_unavailable`,
  `identity_contradiction` or `undecryptable`); a `condition_changes` reason `no_cloud_system` means that no
  cloud connection supplies the system and nothing is requested;
- `circuits`: how many heating circuits (`hc`), hot water circuits (`dhw`) and
  heat sources (`hs`) the gateway lists, `discovery_complete` and
  `identity_check_age_seconds`; since schema 53 also
  `circuit_directories_missing`: how often in a row a circuit directory that
  listed circuits answered 404 or 403 (its circuits are kept; `0` normally);
- `resources`: per read path its template, `freshness`, `available`,
  `age_seconds`, `target_interval_seconds`, `problem` and `absent` (the gateway
  does not offer it); since schema 53 also `transient_not_found`:
  for a path that gave a value and now answers 404 or 403 (missing only for
  now, #166) its `stage` (such answers in a row) and `next_in_seconds`, else
  `null`; an unusable answer of the path ends it, a failed request (for
  example a timeout) keeps it;
- `tree_inventory` (schema 53): the survey of the gateway's tree (see
  [iCom local access](icom-local-access.md#what-it-reads)): `running`,
  `running_paths_read`, `next_in_seconds`, `period_hours`, `max_paths`;
  `last_run` (the last survey that ended, or the running one before any
  ended) with `started_at`, `duration_seconds`, `paths_read`, `end_reason`
  (`complete`, `limit_reached`, `connection`, `failure_series`, `paused`,
  `stopped` or `no_cloud_system`), `not_read` (paths left when it ended),
  `depth_limit_skipped` and `by_result`; `recordings_names` (the names of the
  first level of `/recordings`, none of them read); and `paths`: per path
  `path` (parts that look like an identifier as `{id}`; circuit names such as
  `hc1` and names such as `TB0` stay), `result` (`ok`, `http_403`,
  `http_404`, another `http_<status>` or a category such as
  `request_timeout`), `type`, `unit`, `writeable`, `children` (the number of
  paths a directory names), `listed` (named by a directory), `candidate` (read
  although perhaps not listed) and `cloud_forbidden` (the cloud's discovery of
  this system refused it with 403). Never a value, an ID, a serial number or a
  name. Since schema 53 `listed` is also true for a path read before the
  directory that names it;
- `local_supplements` (schema 53): the readings the cloud refuses that
  the access reads for the cloud's entities (see
  [iCom local access](icom-local-access.md#what-it-reads)): per path `path`,
  `period_seconds`, `state` (`current`, `refused` or `waiting`), `problem`
  (such as `http_403`), `age_seconds`, `reads`,
  `transient_not_found` (as for `resources`) and `display`: whether the entity
  shows the last answer (`shown`) or why not, as a fixed code: `no_answer`, `expired` (older than
  three periods), `null`, `negative`, `out_of_range`, `off_marker` (the entry
  "off" of the state list), `error_marker` (an error entry of the state
  list), `invalid_markers`, `placeholder`, `type_mismatch`, `unit_mismatch`
  or `other`. The rules are those of the entity, for the entity this answer
  gives. Also `device_code`: for `error_marker`
  the name of the error entry of the state list (`open`, `short`, `overflow`,
  `underflow`, `invalid`, `na` or `low_flow`), else `null`. Never a value.

Never part of it: a password or key, the address, the gateway ID, any value
read.

<!-- site:user-2 -->

## Excluded information

- access or refresh tokens, OAuth codes, and redirect addresses;
- the key of the Open Web API and the request IDs (`requestId`) of its
  answers;
- token fingerprints, their key, account names and e-mail addresses;
- gateway IDs, config-entry IDs, serial numbers, and UUIDs;
- IP addresses, MAC addresses, SSIDs, and location data;
- firmware identifiers and complete model names, except the product names
  of the heat generator modules (see [heat generator modules](#heat-generator-modules))
  and the software versions, software identifiers and article numbers of
  the system components in the block `plant` (see [plant model](#plant-model));
- user-defined heating-circuit, hot-water, and schedule names;
- current temperatures, setpoints, operating modes, and energy consumption;
- complete request or response bodies.
