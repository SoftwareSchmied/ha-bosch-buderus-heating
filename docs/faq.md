# Frequently asked questions

## Nefit Easy, ELM Touch or Vulcano ControlConnect: what works?

These thermostats connect through an older connection of their own (XMPP). The
integration signs in to the cloud of the current apps and has no XMPP
connection, so its cloud access cannot reach them. If your system has an iCom
gateway with a local web interface, such as a KM200, IP inside or the IVT/Bosch
IP module, you can connect that gateway locally, also without a cloud account.
See [other
brands](systems/brands.md#nefit-easy-elm-touch-and-vulcano-controlconnect).

## Which app account do I need?

The SingleKey ID of the app your system is connected to: MyBuderus (choose
Buderus in the setup), HomeCom Easy, also for Junkers, Nefit, Worcester,
Vulcano and e.l.m. leblanc (choose Bosch), or IVT Anywhere II (choose Bosch).
Room controllers use EasyControl (Bosch) or MyMode (Buderus). For local access
only, no account is needed. See [sign in with SingleKey
ID](setup.md#sign-in-with-singlekey-id).

## Does it work without the cloud?

Yes, with a local access in your home network. A K40/K40RF gateway (firmware 15.00.01
or newer) is then read, without controls. An iCom gateway such as the KM200 is
read in full and controlled through its local access. With both accesses, the
local readings continue when the cloud is unavailable, and the cloud takes over
the same entities when it is back. See [operation without the
cloud](operation-without-cloud.md).

## Is my gateway supported?

The MX300 and MX400 internet modules and the K30/K30RF and K40/K40RF gateways
work through the cloud, K40/K40RF also locally. The iCom gateways KM200, KM100,
KM50, IP inside, MB LAN 2/LANi and the IVT/Bosch IP module work through the
cloud and locally. Room controllers of the RRC 2.0 platform (TC100.2; CT200
expected, untested) work through the cloud. See [supported
systems](compatibility.md) and [confirmed
installations](confirmed-installations.md).

## Is changing settings from Home Assistant safe?

Before a change, the integration checks again that the setting is writable and
that the value lies within the limits the system currently reports. It sends
the change once, never retries it blindly, and reports it as done only when a
separate read-back confirms it. It changes nothing on its own; writes start
only from you or your automations. See [heating controls](heating-controls.md).

## Why don't I see a certain value?

Entities follow what your system reports, so a value the system does not report
gets no entity. Installer settings and technical or identifying values exist
but are disabled by default; enable them on the device page. After a firmware
update or a change of the system, use **Configure → Search the system again**.
Some readings come only from the local access. See the [entity
catalog](entities.md).

## Does it work with the Energy dashboard?

Yes. Add the electricity of the heat pump as an individual device and the gas
of a boiler as one gas source. The heat pump's own recordings can also go into
the long-term statistics; use either those or the counter entities, not both.
See [Energy dashboard](entities.md#energy-dashboard) and [plant
recordings](recordings.md).

## Marketplace or HACS?

From Home Assistant 2026.11 on, install it from the built-in Marketplace; Home
Assistant 2026.5 to 2026.10 keeps using HACS. Both use the same catalog and the
same releases, and updating Home Assistant to 2026.11 moves an installation
from HACS to the Marketplace automatically. See
[install](setup.md#installation).

## Does it put a load on the cloud?

The requests are grouped and run at fixed intervals. The **Standard** profile
reads operating values every minute, settings and energy values every 5 minutes
and slower information every 15 minutes; **Cloud-friendly** doubles these
intervals. On a rate limit, the cloud requests pause for the time the cloud
asks, at least a minute, also across a restart. See [cloud
pauses](cloud-pauses.md) and [the polling
profile](dialogs.md#cloud-polling-profile).

## Where are the fault codes explained?

Verified codes get a short summary in the fault entities. Other codes carry a
link to the official error-code search; the installation and service manual of
your appliance has the complete list, and the appliance display remains
authoritative. See [faults and notifications](faults.md#decoding-codes).

## Bosch Smart Home thermostats change my boiler. What does Home Assistant show?

Comfort heat and the energy saving function of Bosch Smart Home change the
temporary room setpoint of heating circuit 1, shown as the sensor **Heating
circuit 1 – Temporary room setpoint**; -1 means that the time program applies.
They only work while the circuit follows its time program, so leave it on
automatic. See [Bosch Smart Home thermostats](bosch-smart-home.md).

## Is it an official integration?

No. It is an independent community project under the MIT License, not
affiliated with, endorsed by or supported by Bosch, Buderus, Bosch Home Comfort
or Home Assistant. Names and trademarks are used only to describe
compatibility.
