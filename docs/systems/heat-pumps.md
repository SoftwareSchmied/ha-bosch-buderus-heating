# Bosch and Buderus heat pumps in Home Assistant: what works?

**Short answer:** Yes. Heat pumps such as the Buderus Logatherm WLW176i,
WLW186i, WLW196i and WLW MB AR, the Bosch Compress 5800i AW, 6000 AWM and 7800i
LW and the Junkers Supraeco T show their temperatures, energy and faults in
Home Assistant and are operated through the cloud of your app. On top, the
integration works out the current COP, performance factors and every defrost,
and it can import the heat pump's own recordings into the long-term statistics.

## What you get

| | Cloud | Local (K40/K40RF, iCom) |
| --- | --- | --- |
| Temperatures, pressure, starts, operating hours, energy counters | ✓ | ✓ updated more often |
| Refrigerant circuit, pumps and internal signals | – | ✓ K40/K40RF |
| Heating circuits and hot water: modes, setpoints, extra hot water | ✓ | ✓ iCom only |
| Holidays and time programs | ✓ | – |
| Plant recordings per day, month and year | ✓ | ✓ K40/K40RF |
| Current COP (calculated) | – | ✓ K40/K40RF only, needs the heat output reading of its signal list |
| Performance factors and defrosts (calculated) | ✓ | ✓ |

- **Current COP:** heat output divided by the electrical power while the
  compressor runs; unknown while the heat pump defrosts and while the
  compressor stands or has just started.
- **Performance factors:** today, yesterday, this and the previous month, this
  and the previous year and since commissioning, in total and per mode.
- **Defrosts:** only on heat pumps that defrost, such as air-to-water heat
  pumps, never on brine-to-water ones: whether a defrost is running, and an
  event per finished defrost with its duration, the heat withdrawn and the
  electricity.
- **Recordings:** period entities for yesterday, the previous month and year
  and the current month and year; the hourly values can go into the long-term
  statistics (off by default, **Configure → Plant recordings**).
- **Energy dashboard:** the electricity counters as individual devices, the
  heat counters, and calculated net heat counters without the defrost dips.

Heating circuits also get the heating curve, the room influence and
the control type as settings where the gateway reports them as writable.

## What you need

- A gateway: an MX300 or MX400 internet module (K30/K40 gateways) or an iCom
  gateway.
- The SingleKey ID of the app the heat pump is connected to (not needed for
  local access only).
- For the local readings: a K40/K40RF gateway with firmware 15.00.01 or newer,
  or an iCom gateway with its passwords.

## Set it up

1. Install the integration and add it, with **Cloud and local access** where
   your gateway allows it, otherwise with **Cloud access**.
2. Sign in with the SingleKey ID of your app and select the gateways.
3. Set up the local access: [K40/K40RF](mx400-k40.md) or [iCom](km200-icom.md).
4. Optionally switch on the import under **Configure → Plant recordings** and
   add the counters to the Energy dashboard.

## Running on

Reported by users (details in [confirmed
installations](../confirmed-installations.md)):

- Buderus Logatherm WLW176i and WLW186i (MX400, K40RF): readings, heating and
  hot water controls, holidays, energy counters, local access.
- Buderus Logatherm WLW196i AR split heat pump (MX300, K30): readings, holidays
  (read-only).
- Buderus Logatherm WLW MB-7 AR in a hybrid system (MX400): readings over the
  cloud and the local access.
- Bosch Compress 5800i AW (K40RF): readings over the cloud and locally,
  refrigerant circuit, ventilation unit, and the calculated environmental
  energy, which matched the reporter's own calculation to the last digit.
- Bosch Compress 6000 AWM (iCom IP module): energy recordings matching the app
  to its rounding.
- Bosch Compress 7800i LW brine-to-water heat pump (K40RF): brine temperatures,
  hot water, energy counters, local access.
- Junkers Supraeco T (STM 120-2) brine-to-water heat pump (iCom gateway): basic
  readings over the cloud and local access.
- Buderus Logamax plus GB172i.2 hybrid system with a WLW MB 5 AR heat pump
  (MX300): performance factor since commissioning and the heat pump's own heat
  and electricity.

## Common questions

### Why is there no current COP?

It needs the heat output reading from the signal list of a K40/K40RF local
access. Without it (cloud only or an iCom gateway) there is no current COP; the
performance factors work with the cloud's counters.

### Why does the heat counter dip during a defrost?

While the heat pump defrosts, it takes heat back from the heating or hot water,
so the produced-heat counter falls briefly. The calculated net heat counters
(disabled by default) give the same figures without the dips.

### Which entities go into the Energy dashboard?

The electricity of the heat pump as an individual device, not as a second grid
source. Use either the counter entities or the imported statistics of the
recordings, not both.

## More details

- [Calculated values](../calculated-values.md): COP, performance factors,
  defrosts
- [Plant recordings](../recordings.md)
- [Entity catalog](../entities.md) and [Energy
  dashboard](../entities.md#energy-dashboard)
- [Heating controls](../heating-controls.md)
