# IVT, Junkers, Nefit, Worcester, Vulcano and e.l.m. leblanc in Home Assistant

**Short answer:** Systems registered in the IVT Anywhere II app, and Junkers,
Nefit, Worcester, Vulcano and e.l.m. leblanc systems registered in HomeCom
Easy, use the same cloud as Bosch and Buderus and work the same way: choose
Bosch in the setup and sign in with the SingleKey ID of that app. The older
Nefit Easy, ELM Touch and Vulcano ControlConnect thermostats are different; see
below.

## Which app, which choice

| Your app | Brands | Choose in the setup |
| --- | --- | --- |
| HomeCom Easy | Bosch, Junkers, Nefit, Worcester, Vulcano, e.l.m. leblanc | Bosch |
| IVT Anywhere II | IVT | Bosch |
| MyBuderus | Buderus | Buderus |

The app decides the choice, not the logo on the appliance.

## What you get

The same as with a Bosch or Buderus system; it depends on the gateway:

- [MX400 and K40/K40RF](mx400-k40.md): everything through the cloud, readings
  also locally. The local access recognises K40/K40RF gateways of Bosch,
  Buderus, IVT, Vulcano and Worcester.
- [MX300 and K30/K30RF](mx300-k30.md): through the cloud.
- [iCom gateways](km200-icom.md), including the IVT/Bosch IP module: cloud and
  local access, readings and changes, also without a cloud account.

## What you need

- The system set up in HomeCom Easy or IVT Anywhere II, and the SingleKey ID of
  that app.
- For the local access of an iCom gateway: its gateway password and private
  password (see [KM200 and other iCom gateways](km200-icom.md)).

## Set it up

1. Install the integration and add it with **Cloud access**, or **Cloud and local access**
   where your gateway allows it.
2. Choose Bosch as the brand.
3. Sign in with the SingleKey ID of HomeCom Easy or IVT Anywhere II and select
   the gateways.

## Running on

A Junkers Supraeco T (STM 120-2) brine-to-water heat pump with an HPC400 and an
iCom gateway: basic readings over the cloud and the local access
(0.9.3-beta.8), after the private password had been set on the gateway with the
IVT Anywhere app. If you run a system of one of these brands, please share it
in [Share your
installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81).

## Nefit Easy, ELM Touch and Vulcano ControlConnect

These thermostats connect through an older connection of their own (XMPP). The
integration signs in to the cloud of the current apps and has no XMPP
connection, so its cloud access cannot reach them. The local access works with
iCom gateways that have a local web interface (KM200, KM100, KM50, IP inside,
MB LAN 2/LANi and the IVT/Bosch IP module); these thermostats are not among
them. If your system has one of these gateways, you can connect it through its
[local access](km200-icom.md), also without a cloud account.

## Common questions

### Why choose Bosch for an IVT system?

IVT Anywhere II uses the same cloud as HomeCom Easy, the Bosch app. In the
setup it therefore counts as the Bosch app, and you sign in with the SingleKey
ID of IVT Anywhere II.

### My system is in an older app. What now?

If the app is one of the older device apps of an iCom gateway (for example
MyDevice, EasyRemote or IVT Anywhere), the gateway can be connected through its
local access; the private password you set in that app is the one the
integration needs.

## More details

- [Supported systems](../compatibility.md)
- [Sign in with SingleKey ID](../setup.md#sign-in-with-singlekey-id)
- [Local access for iCom gateways](../icom-local-access.md)
- [Confirmed installations](../confirmed-installations.md)
