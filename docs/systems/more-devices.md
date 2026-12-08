# Wallboxes, air conditioners and more devices

**Short answer:** Besides the heating system, the integration connects further
devices of the same account: wallboxes, air conditioners, dehumidifiers, air
purifiers, water heaters and water softeners such as the Buderus Logawater Soft
WE800i. They work through the cloud; several of their controls are still
expected, untested on a real device and therefore disabled by default.

## What you get

- [Wallboxes](../pointt-wallboxes.md): charging state, energy and charging
  history; start and pause, charging current, boost and charging strategy;
  further settings, disabled by default.
- Air conditioners: [Climate Series](../bacon-air-conditioners.md) and [air
  conditioners on a PointT gateway](../pointt-air-conditioners.md), with
  on/off, mode, target temperature and fan.
- [Dehumidifiers](../bacon-dehumidifiers.md) (Dry 4000i/6000i/8000i) and [air
  purifiers](../bacon-air-purifiers.md) (seven families).
- [Water heaters](../bacon-water-heaters.md) with their operation mode and
  target temperature.
- Water softeners: the [WE800i](../water-softener.md) and the [water softeners
  of the additional cloud](../bacon-water-softeners.md), with salt level, soft
  water, flow and regeneration.

The table below lists every device family with what it shows and operates.

## What you need

- The device added to your account in its app; the integration never pairs a
  device.
- The SingleKey ID of that account.

## Set it up

1. Add the integration with **Cloud access** and sign in.
2. Select the gateways and devices Home Assistant should use; water heaters,
   air conditioners, air purifiers and dehumidifiers are listed separately from
   the gateways.
3. For a device added to the account later, open **Configure → Connections**,
   choose the cloud access and then **Search and select devices**.

## Running on

Reported by users (details in [confirmed
installations](../confirmed-installations.md#additional-devices)):

- Bosch Power Charge 7000i S wallbox (software 5.3.0): the charging history,
  and the lifetime energy counter matches the wallbox app.
- Bosch Dry 6000i dehumidifier: controls reported as working.
- Two Bosch air conditioners: availability and room temperature, stable for two
  days.
- Buderus Logawater Soft WE800i: salt level, available soft water, flow,
  regeneration state, time until the next regeneration and low salt; controls
  not tested.

## Common questions

### Which wallbox controls are disabled?

Load management, phase limits, lock, name, prices and the solar supplement
are disabled by default; the charging controls (start, pause, charging
current, boost, charging strategy) are enabled. All of them are expected,
untested on a real wallbox. You can enable the others on the device page of
the wallbox.

### Do these devices have a local access?

No. The local access covers only the heating system of a gateway; all other
device families are connected through the cloud.

## Overview of all device families
