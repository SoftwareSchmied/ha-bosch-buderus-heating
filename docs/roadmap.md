# Roadmap

## Current release

Since 2026-12-21, **0.9.5 is the current stable release**. The
[CHANGELOG](../CHANGELOG.md) lists what each release contains and what was
tested on real systems; [confirmed installations](confirmed-installations.md)
lists the systems owners have reported.

The 0.9 line so far:

- **0.9.5** (2026-12-21) reads the K40/MX400 local access in two tracks,
  can read up to ten chosen values every 10 seconds and recovers more calmly
  after pauses on a weak link, lets every settings form of **Configure** go
  one step back without saving, names many more readings of K30/K40 and iCom
  gateways and reads air conditioners on a PointT gateway from their function
  lists.
- **0.9.4** (2026-12-07) read an iCom system in full through its local access
  when the cloud access is switched off, netted the defrosts in the energy of
  finished months, added the heating curve, the room influence and the control
  type of a heating circuit as settings and lowered the load of the local
  access of a K40.
- **0.9.3** (2026-11-30) added the local access for iCom gateways, also
  without a cloud account, gave entities the entity IDs of their current
  names, enabled everyday controls by default and added more functions for
  room controllers, hybrid systems, hot water and holidays.
- **0.9.2** (2026-11-19) added calculated values such as the COP, the heat
  pump's own recordings and controls for more device families, among them
  wallboxes.
- **0.9.1** (2026-11-14) fixed the cloud sign-in of 0.9.0
  ([#127](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/127));
  since then the integration shows and revokes old tokens on a local
  gateway, follows a gateway to a new address and names the heat generator
  models.
- **0.9.0** (2026-11-13) added the local access to K40/K40RF gateways,
  operation without the cloud, the room controllers of the RRC 2.0 platform,
  the weekly schedule editor and the firmware entity.

The releases before laid the cloud foundation: the sign-in with SingleKey ID,
the dynamic discovery of every system, faults and notifications, energy
counters, holidays, the controls dialog and the further devices of an
account (water heaters, air conditioners, air purifiers, dehumidifiers, water
softeners and wallboxes). Since 2026-10-20 the integration is in the default
catalog that the Marketplace of Home Assistant 2026.11 and newer and HACS use
([hacs/default#10040](https://github.com/hacs/default/pull/10040)); thank you
to the HACS maintainers for reviewing it.

## What comes next

The next steps come from the reports and diagnostics of real systems:

- **Confirmation on real systems:** the named local signals of further
  heating circuits, hot water circuits and heat pumps, air conditioners read
  from their function lists and the recovery of the local access on a weak
  Wi-Fi link.
- **More values of K30/K40 systems:** names for values that still appear
  unnamed or disabled.
- **iCom gateways:** diagnostics that tell why a value stays empty when the
  system is read through the local access only.
- **Every value a system sends:** each gets an entity; where its meaning is
  not certain yet, the entity starts disabled.

The order can change with new reports. Ideas and reports are welcome in the
[discussions](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions)
and [issues](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues).

## Principles

- Every value a system sends gets an entity; paths a system does not have stay
  absent instead of producing entities without a function.
- A change is checked against the limits the system reports, sent once and
  read back; it is never repeated automatically.
- Requests to the cloud stay within its limits, and the integration pauses
  when the cloud asks for it (see
  [how often the integration asks the cloud](request-behavior.md)).

## Not planned

The network configuration of a gateway, pairing devices, a factory reset, raw
EMS commands, removing a gateway and the user administration stay in the
manufacturer's app.

## Release gate for 1.0

- [x] At least three distinct installation profiles
  ([confirmed installations](confirmed-installations.md)).
- [x] Tests on real Bosch and Buderus systems.
- [x] MX300 plus at least one K30/K40/MX400 profile.
- [ ] A 30-day run without rate-limit cascades.
- [x] Measured cloud request load documented
  ([load measurement](release.md#load-measurement-for-090-alpha2)).
- [ ] Real reauthentication and batch/single-read fallback tests.
- [ ] Write and read-back evidence on real equipment for every released
  control.
- [ ] No known silent write failures or unhandled enum values.
- [x] Privacy-redacted Home Assistant diagnostics.
- [x] At least 95 percent automated test coverage.
- [x] HACS and hassfest validation passing.
- [x] Review for the default catalog completed on 2026-10-20.
- [ ] Complete installation, removal, privacy, troubleshooting and migration
  documentation.
- [x] Migration tests for config entries and unique IDs.
