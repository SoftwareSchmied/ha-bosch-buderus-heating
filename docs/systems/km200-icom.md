# Buderus KM200 in Home Assistant: what works?

**Short answer:** Yes. The KM200 and the other iCom gateways (KM100, KM50, IP
inside, MB LAN 2/LANi and the IVT/Bosch IP module) work through the cloud of
your app and through a local access in your home network that reads and changes
the system. If one way cannot take a change, the other takes over, and without
a cloud account the whole system runs through the local access alone.

## What you get

| | Cloud | Local (home network) |
| --- | --- | --- |
| Readings: temperatures, circuit and hot water status, setpoints, modulation, flame, pressure, energy and operating counters | ✓ | ✓ next to the cloud; without a cloud account the whole system |
| Controls: heating circuits, hot water, numbers, selections and switches | ✓ | ✓ |
| Holiday periods, time programs, gateway clock | ✓ | – (always through the cloud) |
| Faults | ✓ | ✓ from the gateway's own fault list |
| Recordings (energy history), firmware update list | ✓ | – |

While **Use local values for existing entities** is on (the default for an iCom
access), a reading that both deliver shows the current local value, and a
change goes through the local access first while it is ready. Every change is
read right before, sent once and only reported as done when a later reading
shows the new value. A system whose cloud access is switched off runs fully
through its local access, with its controls and faults.

## What you need

- The gateway password from the sticker on the device.
- The private password of the gateway (4 to 16 characters), set in the old
  device app (for example MyDevice, EasyRemote or IVT Anywhere) with the phone
  in the same Wi-Fi as the gateway, or in the current app (HomeCom Easy,
  MyBuderus) while pairing it. Pairing in the current app asks for a new one if
  none is stored, but does not always set it on the gateway, so the old device
  app is the safer way. The integration never sets this password itself.
- For the cloud: the SingleKey ID of the app the gateway is connected to.
  Without a cloud account: the gateway ID from the sticker instead.
- Optionally the gateway's address; left empty, the integration searches the
  home network. A fixed address (a reservation in the router) is recommended.

## Set it up

1. Add the integration with **Cloud and local access**, choose the brand of
   your app and sign in; the setup continues with the local access by itself.
   For an existing entry, open **Configure → Connections → Set up local access (iCom gateway)**.
2. Without a cloud account, choose **Local access only** instead, then **iCom gateway**,
   and enter the gateway ID as well.
3. Enter the address (or leave it empty), the gateway password and the private
   password.

Without a cloud account, the first discovery reads the gateway one path after
the other and can take several minutes. A cloud access added later with **Connect cloud access**
continues the same devices and entities.

## Running on

Reported by users (details in [confirmed
installations](../confirmed-installations.md)):

- Buderus Logamax plus GB172 gas condensing boiler with a Logamatic RC310 and a
  Logamatic web KM200: readings over the cloud and the local access.
- Bosch Compress 6000 AWM air-to-water heat pump with an iCom IP module: the
  heat and electricity recordings matched the app to its rounding.
- Junkers Supraeco T (STM 120-2) brine-to-water heat pump with an HPC400 and an
  iCom gateway: basic readings over the cloud and the local access.
- Logamatic web KM200: creating, editing and deleting holidays over the cloud.

## Common questions

### The setup says the answer could not be decrypted. What now?

Most often the private password differs from the one the gateway has. Set it
again, preferably in the old device app, and enter the same one here. If the
dialog says that no private password is stored, set one the same way.

### Does the local access put a load on the gateway?

It sends one request at a time with a gap of at least one second, reads live
values every two minutes at the earliest and pauses after failures. If the
gateway stops answering altogether, switch the access off under **Connections**,
interrupt the gateway's power for a moment and switch the access on again.

### What is missing without a cloud account?

Recordings, the firmware update list and the optimised tariff hours of a heat
pump. Holiday periods, time programs and the gateway clock are not written; the
holiday calendar shows the gateway's holidays without offering a change.

### Can I use the Open Web API?

No. The Open Web API serves only K30/K30RF and K40/K40RF gateways and refuses
iCom gateways. An iCom system uses the app account (SingleKey ID), the local
access or both. In the setup, the answer **My device is another one (iCom, K21)
or I don't know** leads to these ways
([Which access suits me?](../access-guide.md)).

### Can I see when Bosch Smart Home thermostats ask for heat?

Yes, through the temporary room setpoint of heating circuit 1, which comfort
heat and the energy saving function of Bosch Smart Home change. See [Bosch
Smart Home thermostats](../bosch-smart-home.md).

## More details

- [Local access for iCom gateways](../icom-local-access.md), including
  [writing](../icom-local-access.md#writing), [without a cloud
  account](../icom-local-access.md#without-a-cloud-account) and [privacy and
  security](../icom-local-access.md#privacy-and-security)
- [Cloud access, local access and operation without the
  cloud](../operation-without-cloud.md)
- [Add the integration](../setup.md#add-the-integration) and [Which access
  suits me?](../access-guide.md)
- [Supported systems](../compatibility.md)
