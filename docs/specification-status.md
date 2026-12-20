# Project status

This page shows what is implemented, what was tested on real systems and what
remains open. It describes code that exists and was tested, not plans; the
plans are in the [roadmap](roadmap.md).

Status of **0.9.5**, the current stable release since 2026-12-21. What each
release contains, and what was tested on real devices, is in the
[CHANGELOG](../CHANGELOG.md); the installations reported so far are in
[confirmed installations](confirmed-installations.md). Unless the CHANGELOG
or that page says otherwise, a function is tested with simulated gateways and
answers, and a new writing path is expected, untested on a real installation.

## Status by area

| Area | Status | Main remaining work |
|---|---|---|
| Systems and gateways | K30/K30RF, K40/K40RF, MX300, MX400, iCom gateways (KM200, KM100, KM50, IP inside, MB LAN 2) and room controllers of the RRC 2.0 platform (TC100.2, CT200); see [supported systems](compatibility.md) | A CT200 has not been reported yet |
| Sign-in | SingleKey ID with the account of MyBuderus, HomeCom Easy or IVT Anywhere II; renewal of the sign-in and recovery of the connection (see [connection recovery](connection-recovery.md)) | Real reauthentication and endurance tests |
| Local access | K40/K40RF (MX400) and iCom gateways, also without a cloud account; operation without the cloud (see [cloud and local access](operation-without-cloud.md)) | The local readings of further heating circuits, hot water circuits and heat pumps of a K40 on a real system |
| Discovery | Dynamic, without assuming `hc1`, `dhw1` or `hs1`; search again after a firmware update or a change of the system (see [reconfiguration](reconfiguration.md)) | Observe more installation profiles |
| Polling and cloud limits | Grouped reads, pauses after rate limits, partial results (see [request behaviour](request-behavior.md)) | A 30-day run without rate-limit cascades |
| Readings | Heating circuits, hot water, heat sources, energy, system values, faults and notifications (see [entities](entities.md)) | Names for values that still appear unnamed or disabled |
| Energy and calculated values | Direct counters, calculated environmental energy, COP and performance factors, defrosts, the system's own recordings with their import into the statistics (see [calculated values](calculated-values.md)) | Long-term observation on more systems |
| Controls | Checked against the reported limits, sent once and read back; everyday controls enabled by default | Write and read-back evidence on real equipment for every control |
| Schedules and holidays | Weekly schedule editor, holiday calendar, older holiday formats of iCom and WDDW2 (see [holiday periods](holiday-periods.md)) | Editing switch points on a real room controller |
| Room controllers | Everyday functions confirmed on a TC100.2 (see [room controllers](room-controllers.md)) | The other functions on real controllers |
| Further devices | Wallboxes, air conditioners, dehumidifiers, air purifiers, water heaters and water softeners (see [device families](device-support-plan.md)) | Several controls are untested on real devices |
| Diagnostics | Automatically redacted download per entry and per device, schema 56 (see [diagnostics](diagnostics.md)) | Observe more real support cases |
| Tests and checks | At least 95 percent coverage; HACS, hassfest and CodeQL; the full suite on Home Assistant 2026.5.4, 2026.9.2 and the current release | – |

## Accepted deviations

- Energy data is read every 5 minutes (10 with the cloud-friendly profile)
  instead of every 10 minutes.
- Static values are read during discovery only and not again after 24 hours.

Both deviations are accepted for this project. What stays in the Bosch or
Buderus app, and where the integration deliberately works differently from
the app, is listed in
[compatibility](compatibility.md#done-in-the-app-and-deliberate-differences).
