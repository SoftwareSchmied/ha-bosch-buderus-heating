# TC100.2 and CT200 room controllers in Home Assistant: what works?

**Short answer:** Room controllers of the RRC 2.0 platform, such as the TC100.2
and the CT200, work through the cloud: every zone gets its own climate entity,
with programs, a temporary setpoint, absences, boost, away mode, hot water and
the radio devices. The everyday functions are confirmed on a real TC100.2; the
CT200 is built in and expected, untested, and I would be glad about the first
report from a real system.

## What you get

| Function | Status on a TC100.2 |
| --- | --- |
| Zone readings, manual or schedule mode, manual setpoint | confirmed |
| Temporary setpoint and its clear button, **Advance next switch point** | confirmed |
| Program selection per zone, with the program names | confirmed |
| Open window detection of a zone | confirmed (off and on) |
| Absences: a one-day absence created and deleted | confirmed |
| Boost, away mode, hot water mode | confirmed |
| Radio devices with battery and valve state | look right |
| Editing switch points, heating circuit settings, fault and maintenance sensors, energy history | expected, untested |
| CT200 (every function) | expected, untested |

The integration recognises these controllers by their resources, never by a
model name. Every change is checked against the controller's limits, sent once
and read back. There is no local access for room controllers.

## What you need

- The controller set up in its current app, EasyControl (Bosch) or MyMode
  (Buderus), with a SingleKey ID.
- In the setup, the brand of that app.
- A controller with older firmware appears in the account's device list only
  after its firmware has been updated and it has been set up in the current app
  with the SingleKey ID.

## Set it up

1. Install the integration and add it with **Cloud access**.
2. Choose the brand of the app in which the controller is set up and sign in
   with its SingleKey ID.
3. Select the controller.
4. Change the heating schedules under **Configure → Room controller schedules**.

## Running on

Reported by a user (details in [confirmed
installations](../confirmed-installations.md)): a Buderus Logano plus GB212 gas
condensing boiler (GB212-22 H) with a Logamatic TC100.2 with five zones,
built-in Wi-Fi and firmware 05.04.00. Confirmed there: readings, faults and
notifications, the start counter, the zone setpoints, modes, schedule
selection, temporary setpoint, advance to the next switch point, open window
detection and absences, the hot water mode, boost, away mode and the radiator
thermostats.

## Common questions

### Does the CT200 work?

The CT200 belongs to the same platform and is built in, but no real CT200 has
been reported yet. If you have one, please share how it works in [Share your
installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81),
ideally with the [diagnostics](../diagnostics.md#download-diagnostics). If the
sign-in cannot read it, the diagnostics show `access_reason:
scope_or_permission_denied`.

### What stays in the app?

Changing the heating system type, creating, renaming and deleting rooms,
pairing and removing radio devices, and the EcoDesign export.

### Can I use the controller without the cloud?

No. No local interface is documented for these controllers, and their app
connects only through the cloud.

## More details

- [Room controllers: all functions](../room-controllers.md), with what is
  confirmed and what is expected, untested
- [RRC zones and schedules](../rrc-zones-and-schedules.md)
- [Zone controls](../zone-controls.md)
- [Faults and notifications](../faults.md)
