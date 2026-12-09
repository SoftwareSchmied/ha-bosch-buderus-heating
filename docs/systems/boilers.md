# Gas and oil boilers in Home Assistant: what works?

**Short answer:** Yes. Gas and oil boilers such as the Buderus Logamax plus
GB172, GB172i.2 and GBH192i.2 and the Logano plus GB212 work behind an
MX300/MX400 internet module, a K30/K40 gateway, an iCom gateway such as the
KM200 or a TC100.2 room controller. You get the burner, temperatures, hot
water, heating circuits, faults and energy, operated through the cloud of your
app, and behind a K40/K40RF or iCom gateway also read locally.

## What you get

| | Cloud | Local (K40/K40RF, iCom) |
| --- | --- | --- |
| Supply and return temperature, system pressure, modulation, heat source active, starts | ✓ | ✓ |
| Heating circuits and hot water: modes, setpoints, boost | ✓ | ✓ iCom only |
| Holidays and time programs | ✓ | – |
| Faults and notifications | ✓ | ✓ |
| Energy counters | ✓ | ✓ depending on the model |

Where a K30/K40 gateway counts the burner energy and the produced heat, the
integration works out a boiler efficiency per period (expected, untested on a
real boiler); hybrid systems get none, because their counters include the heat
pump's heat. Where an appliance reports only its current power and no counter,
the integration adds an energy estimate from that power.

## What you need

- A gateway: MX300/MX400, K30/K40, an iCom gateway (KM200, KM100, KM50, IP
  inside, MB LAN 2/LANi) or a room controller of the RRC 2.0 platform such as
  the TC100.2.
- The SingleKey ID of the app the boiler is connected to (an iCom gateway also
  works without a cloud account).
- For the local readings: a K40/K40RF gateway with firmware 15.00.01 or newer,
  or an iCom gateway with its passwords.

## Set it up

1. Install the integration and add it with **Cloud and local access** where
   your gateway allows it, otherwise with **Cloud access**.
2. Sign in with the SingleKey ID of your app and select the gateways.
3. Set up the local access: [K40/K40RF](mx400-k40.md) or [iCom](km200-icom.md).

## Running on

Reported by users (details in [confirmed
installations](../confirmed-installations.md)):

- Buderus Logamax plus GB172 (Logaplus M GB172) wall-hung gas condensing boiler
  with a Logamatic RC310, a KM200 and an MX400: readings over the cloud and
  locally, the local access with the KM200, and boost and changed temperatures.
- Buderus Logamax plus GBH192i.2 (GBH192i.2-25 H) with an MX300: readings,
  energy counters, hot water, faults, holidays (read-only).
- Buderus Logamax plus GB172i.2 in a hybrid system with an MX300: readings, the
  hybrid strategy and energy prices (read-only), writing the electricity price.
- Buderus Logano plus GB212 (GB212-22 H) floor-standing gas condensing boiler
  with a TC100.2 (five zones): readings, faults, the start counter, the room
  controller zones, hot water mode, boost and away mode.
- Buderus Logano G125 BE oil boiler: the start counter (with a fix of the
  reporter's own).

## Common questions

### Which entity is the gas in the Energy dashboard?

Add one gas source only: **… – Burner** where the energy counters report a
burner part, otherwise **Energy (estimated from current power)**. The boiler's
auxiliary electricity is electricity, an individual device at most.

### Can I read a boiler locally?

Yes, behind a K40/K40RF gateway with firmware 15.00.01 or newer, or an iCom
gateway such as the KM200, which also takes changes locally. A TC100.2 room
controller and a K30/K30RF gateway work through the cloud only.

### How are fault codes shown?

Faults appear with their code and, for verified codes, a short summary; for
other codes a link to the official error-code search. The appliance display
remains authoritative.

## More details

- [Faults and notifications](../faults.md)
- [Boiler efficiency](../calculated-values.md#boiler-efficiency-k30k40) and
  [Energy dashboard](../entities.md#energy-dashboard)
- [Start counters](../start-counters.md)
- [Heating controls](../heating-controls.md)
- [Bosch Smart Home thermostats](../bosch-smart-home.md) on a boiler with an iCom gateway
