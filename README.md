<p align="center">
  <img src="https://raw.githubusercontent.com/SoftwareSchmied/ha-bosch-buderus-heating/main/custom_components/bosch_buderus_heating/brand/icon.png" width="128" height="128" alt="Bosch/Buderus Home Comfort icon">
</p>

<h1 align="center">Bosch/Buderus Home Comfort</h1>

<p align="center">
  Connect compatible Bosch and Buderus heating, cooling, hot-water, air-treatment and water-softening devices to Home Assistant, including wallboxes.
</p>

<p align="center">
  <a href="https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/actions/workflows/ci.yml"><img src="https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/actions/workflows/codeql.yml"><img src="https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/actions/workflows/codeql.yml/badge.svg" alt="CodeQL"></a>
  <a href="https://github.com/hacs/default/pull/10040"><img src="https://img.shields.io/badge/HACS-Default-41BDF5.svg" alt="Available in the default HACS catalog"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow.svg" alt="MIT License"></a>
</p>

Bosch/Buderus Home Comfort (formerly Bosch/Buderus Heating) is a Home Assistant
integration. Entities follow what each system reports, so only
supported readings and controls appear.

The cloud access (sign-in of the Bosch or Buderus app, PointT) works for all
supported systems. A local access in your home network updates many readings
more often (on K40/K40RF also with values the cloud does not offer) and keeps
readings and current faults coming when the cloud is unavailable; when it is
back, the same entities carry on with their history. You can use it together with the cloud or alone:

- **K40/K40RF gateways** (for example an MX400 internet module, firmware
  15.00.01 or newer): the local access reads; changes go through the cloud.
- **iCom gateways** (KM200, KM100, KM50, IP inside, MB LAN 2/LANi, IVT/Bosch
  IP module): the local access reads and changes; the cloud and the local
  access take over for each other, also without a cloud account
  ([iCom local access](docs/icom-local-access.md)).

<table>
  <tr>
    <td align="center" width="50%">
      <a href="docs/images/hydraulic.png"><img src="docs/images/hydraulic.png" width="380" alt="Live heat pump schematic with outdoor unit, indoor unit, hot water cylinder, measured values at each sensor and live COP"></a><br>
      <sub>Live hydraulic view with values at each measuring point</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/images/timeline.png"><img src="docs/images/timeline.png" width="380" alt="6-hour timeline of compressor, pumps and valves with two defrosts, above a flow and return temperature chart"></a><br>
      <sub>Operating states over time: compressor, pumps, valves, defrost</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/images/controls.png"><img src="docs/images/controls.png" width="380" alt="Thermostat card for heating circuit 1 next to tiles for operating mode, season mode, maximum flow temperature, hot water mode and holiday status"></a><br>
      <sub>Control heating, hot water and holiday mode from Home Assistant</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/images/energy.png"><img src="docs/images/energy.png" width="380" alt="Bar chart of daily heat produced and electricity used, with tiles for live COP and performance factors"></a><br>
      <sub>Energy per day, live COP and performance factors</sub>
    </td>
  </tr>
  <tr>
    <td align="center" colspan="2">
      <a href="docs/images/defrosts.png"><img src="docs/images/defrosts.png" width="770" alt="Table of the defrosts of the last 10 days with duration, stages, heat withdrawn from heating and hot water, electricity and outdoor temperature"></a><br>
      <sub>Every defrost of the last 10 days: duration, heat withdrawn from heating and hot water</sub>
    </td>
  </tr>
</table>

<sub>Examples from my own dashboard, built on the entities of this integration. The schematic, the timeline and the defrost table are cards of my own and not part of the integration; the other two are standard Home Assistant cards.</sub>

### Built around what your system reports

- **Discovers your system:** entities come from what each gateway, room controller or device actually reports – including its writable values, options and limits – so you see the readings and controls your system has, and nothing it hasn't.
- **Safe changes:** every change is checked against what the device reports, sent once and only confirmed when the device reads back the new value.
- **Cloud and local, with fallback:** a local access in your home network (K40/K40RF, iCom) adds faster readings and keeps readings and faults coming when the cloud is unavailable; on iCom gateways changes also take the other way when one is unavailable.
- **Gentle on the cloud:** grouped requests, fixed intervals, a cloud-saving profile and automatic pauses on rate limits or outages.
- **Energy you can use:** the system's own recordings as long-term statistics, plus calculated COP, performance factors and boiler efficiency.
- **Everyday control where your system reports it:** schedules, holidays, room-controller programs, hybrid strategy and tariffs, hot water and cooling; a few settings stay in the app ([what stays in the app](docs/compatibility.md#done-in-the-app-and-deliberate-differences)).
- **Built to be relied on:** fault texts and repairs, privacy-filtered diagnostics, 19 languages and more than 21,000 automated tests.

> [!IMPORTANT]
> **0.9.4 is the current version** and needs Home Assistant 2026.5.0 or newer.
> Updating from 0.8.x? Make a full backup first, see [Updating](#updating).

> [!NOTE]
> **New in 0.9.4:** an iCom system with its cloud access switched off now runs fully through its [local access](docs/icom-local-access.md), with its controls and faults; the energy of finished months nets the defrosts; and heating circuits get the heating curve, the room influence and the control type as settings where the gateway reports them as writable. Local access for iCom gateways such as KM200, IP inside or the IVT/Bosch IP module came with 0.9.3.

## Features

- Readings of heating circuits, hot water, heat sources, system pressure, starts and operating hours
- Cumulative energy counters, including a calculated environmental energy
- Calculated values: what a heating circuit is doing, defrosts, current COP and performance factors ([calculated values](docs/calculated-values.md))
- The heat pump's own recordings per day, month and year, optionally as long-term statistics ([plant recordings](docs/recordings.md))
- Controls for operating modes, setpoints, hot water, extra hot water, Silent Mode and away mode, where the system offers them
- **Operate appliance** dialog with heating-circuit climates and a native hot-water entity
- Heating, hot water, cooling, zone and ventilation schedules with a weekly view and the action `set_switch_points` (beyond hot water program A expected, untested), and holiday periods with calendar
- Faults, warnings and maintenance messages with bell notifications and events for automations
- Room controllers of the RRC 2.0 platform: zones, programs, absences, radio devices
- A climate entity per zone of a zone controller such as an MX400 with radio room thermostats (expected, untested; [zone controls](docs/zone-controls.md#zone-climate))
- Optional **local access** that updates many readings more often and keeps them available without the cloud (read-only on K40 gateways; on iCom gateways also changes, with the cloud and the local access taking over for each other)
- Additional device families: water heaters, air conditioners, air purifiers, dehumidifiers, the WE800i water softener and wallboxes (controls expected, untested)
- Redacted diagnostics and texts in 19 languages

What changed in each version is in the [changelog](CHANGELOG.md) and the
[release notes](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/releases).

<a id="compatibility"></a>
<a id="confirmed-installations"></a>

## Supported systems

| System | Cloud | Local (home network) |
|---|:---:|:---:|
| K40/K40RF gateways (MX400 internet module, K40 RF Connect-Key) on heat pumps and boilers | ✓ | ✓ readings, firmware 15.00.01 or newer; alone or together with the cloud |
| K30/K30RF gateways (MX300 internet module, K30 RF Connect-Key) | ✓ | – |
| iCom gateways (KM200, KM100, KM50, IP inside, MB LAN 2/LANi, IVT/Bosch IP module) | ✓ when connected to the Bosch or Buderus app | ✓ readings and changes, with a fallback between cloud and local access, also without a cloud account ([iCom local access](docs/icom-local-access.md)) |
| RRC 2.0 room controllers (TC100.2, CT200) | ✓ | – |
| Wallboxes | ✓ | – |
| Air conditioners, dehumidifiers, water heaters, air purifiers, WE800i water softener | ✓ (expert settings disabled by default, can be enabled) | – |

Examples of heating systems (details in [confirmed installations](docs/confirmed-installations.md)):

- **K40/K40RF:** air-to-water heat pumps Logatherm WLW176i, WLW186i and Bosch Compress 5800i AW and the brine-to-water heat pump Bosch Compress 7800i LW, confirmed.
- **K30/K30RF:** split heat pump Logatherm WLW196i AR, gas boiler Logamax plus GBH192i.2 and hybrid system Logamax plus GB172i.2, confirmed (readings, partly holidays read-only).
- **iCom:** gas boiler Logamax plus GB172 with KM200, confirmed (readings only).
- **RRC 2.0:** gas boiler Logano plus GB212 with TC100.2, confirmed; CT200 expected, untested.

Access and brands:

- **Local on K40/K40RF** needs firmware 15.00.01 or newer and only reads;
  with **both**, the local access reads and the cloud handles every change.
  Local access is confirmed on heat pumps, expected on boilers.
- Room controllers and the other device families are cloud only; iCom
  gateways read and write locally, with a fallback between cloud and local
  access ([iCom local access](docs/icom-local-access.md)). The other device families
  still need checks on real devices.
- **Brands:** sign-in with the Bosch or Buderus app; the confirmed
  installations are Buderus systems and two Bosch heat pumps. IVT, Junkers, Nefit, Worcester and
  Vulcano use the same cloud and are expected to work, not confirmed yet.
- **Not covered:** Matter devices, arbitrary MQTT devices and gateway network
  administration.

Details: [supported systems](docs/compatibility.md#supported-systems-at-a-glance),
[confirmed installations](docs/confirmed-installations.md),
[device families](docs/device-support-plan.md),
[room controllers](docs/room-controllers.md) and what is actually tested in the
[project status](docs/specification-status.md).

## Installation

Requirements: Home Assistant 2026.5.0 or newer and a SingleKey ID account
already connected to the Bosch or Buderus app (not needed for local access
only). The integration is in the community catalog that both the Marketplace
and HACS use.

[![Open this repository in the Marketplace or HACS of your Home Assistant.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=SoftwareSchmied&repository=ha-bosch-buderus-heating&category=integration)

<a id="2-install-boschbuderus-heating"></a>

**Home Assistant 2026.11 or newer: Marketplace**

1. Open **Settings → Marketplace** (German: **Einstellungen → Marketplace**).
   The first time, read the notice and confirm it.
2. Search for **Bosch/Buderus Home Comfort**, open it, select **Install** and
   confirm the version with **Install**.
3. The setup usually opens directly; otherwise continue with
   [Add the integration](#add-the-integration). Restart Home Assistant only
   if the Marketplace asks for it.

**Home Assistant 2026.5 to 2026.10: HACS**

1. Open **HACS**, search for **Bosch/Buderus Home Comfort** and select **Download**
   ([installing HACS](https://www.hacs.xyz/docs/use/download/download/)).
2. Restart Home Assistant.

Already installed through HACS? Updating Home Assistant to 2026.11 moves it to
the Marketplace automatically; there is nothing to reinstall. Not found? See the
[search troubleshooting](docs/setup.md#not-found-in-the-marketplace-or-hacs-search).

## Add the integration

Open **Settings → Devices & services → Add integration**, search for
**Bosch/Buderus** and choose the connection:

- **Cloud access:** readings and all controls. Select the brand of your app and
  sign in with its SingleKey ID; Home Assistant never asks for the password.
- **Cloud and local access** (recommended when possible): the same, plus the
  local gateway. Changes go through the cloud; an iCom gateway sends them the
  same way as its readings, with the other way taking over when the first
  cannot ([writing](docs/icom-local-access.md#writing)).
- **Local access only:** on a K40/K40RF gateway readings only, no controls. An
  iCom gateway set up this way gets the entities and controls of a cloud
  system, through its local access
  ([without a cloud account](docs/icom-local-access.md#without-a-cloud-account)).

The illustrated [setup guide](docs/setup.md) shows every step, including the
[SingleKey ID sign-in](docs/setup.md#sign-in-with-singlekey-id) and the
[local access](docs/setup.md#set-up-the-local-access). Never share the return
address of the sign-in; it contains a one-time code.

To add, test, sign in again or remove a cloud or local access later, open the gear
icon (**Configure**) of the entry and choose **Connections**.

![Integration page with the gear icon (Configure) of the entry highlighted](docs/images/setup/configure-connections.png)

## Entities and dashboards

Entity names start with the part of the system, for example
`Heating circuit 1 – Operation mode` or `Hot water – Actual temperature`.
Everyday readings and controls are enabled; installer settings and technical
and identifying values stay disabled. The [entity catalog](docs/entities.md) lists every entity with
its source, default state and polling interval.

### Works with

- [Heat Pump Hydraulic Card](https://github.com/Sturmi77/heatpump-hydraulic-card):
  a dashboard card that draws the heat pump's hydraulics with live values;
  it has a preset for this integration (`preset: bosch_buderus_heating`,
  see [using the hydraulic card](docs/entities.md#using-the-heat-pump-hydraulic-card)).
- [Wärmewacht](https://github.com/waermewacht/integration): a health check
  of the heat pump built on this integration's energy counters, compressor
  status and temperatures, with performance factors per mode, cycling and
  defrosts. Its template finds the system during setup.
- [Heat pump metrics](https://bosch-buderus-wp.github.io/metrics): a community
  site with real performance figures of Compress 5800i/6800i AW and
  Logatherm WLW176i/186i heat pumps (performance factors, energy use, heating
  curve, building comparison), by year, month and day. Owners can add their
  own system; the site's participation guide (German) explains how.

<a id="unreleased-development-work"></a>
<a id="new-pointt-controls-in-beta7"></a>

## Controls and safety

- Before a change, the integration checks again that the setting is writable and the value lies within the limits the system currently reports.
- It sends one write request and never retries it blindly. A change that needs several requests, such as a variable tariff setpoint, sends each of them once; if the values read afterwards do not fit, the values from before are written back and the change is reported as failed.
- A separate read-back must confirm the result; otherwise Home Assistant reports the change as failed. Where a device cannot confirm it, such as the valve calibration of a room controller, the result says so.
- The integration changes nothing on its own; writes start only from you or your automations.

See [heating controls](docs/heating-controls.md) and
[PointT hot water](docs/pointt-hot-water.md).

## Updating

New versions appear under **Settings → Updates** (Marketplace, Home Assistant
2026.11 or newer) or in HACS; read the release notes, select **Update** and
restart Home Assistant. From 0.8.x the configuration entry moves to storage
format 4, which 0.8.x cannot load: make a full Home Assistant backup before you update,
because going back is only possible by restoring it. 0.9 needs Home Assistant
2026.5.0 or newer. See [updating](docs/setup.md#updating).

## Feedback, support and diagnostics

**Feedback on 0.9.x:** please share how the integration works on your system in the [0.9.x feedback discussion](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/111). Let Home Assistant run for at least a few hours first (ideally half a day, so that slower readings, counters and the firmware check have values), then attach the diagnostics of the entry: **Settings → Devices & services → Bosch/Buderus Home Comfort → ⋮ next to the entry (under "Hubs") → Download diagnostics** (the file name starts with `config_entry-`; the diagnostics of a single device do not contain the details). The file is redacted (no serial numbers, tokens, e-mail or addresses), but please have a quick look before posting. It lets me check that everything on your system is read and shown correctly, and it adds your heat generator model to the model table.

- **Questions and ideas:** [GitHub Discussions](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions)
  (**Questions and help**, **Ideas and requests**, **Installations and examples**), please in English.
- **Your system:** add it to [Share your installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81).
- **Bugs:** open an [issue](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/new/choose).
  Check the [troubleshooting](docs/setup.md#troubleshooting) first, download the
  diagnostics of the entry (as above) before reloading, and note the time and exact message.

Never publish tokens, sign-in return addresses, gateway IDs, serial numbers or
unredacted API responses. The [diagnostics guide](docs/diagnostics.md) explains
what the report contains.

## Documentation

- **Getting started:** [setup guide](docs/setup.md), [reconfiguration](docs/reconfiguration.md), [settings dialog](docs/dialogs.md), [cloud and local access](docs/operation-without-cloud.md), [source selection](docs/source-selection.md)
- **Operating:** [heating controls](docs/heating-controls.md), [PointT hot water](docs/pointt-hot-water.md), [holiday periods](docs/holiday-periods.md), [older holiday formats](docs/legacy-holidays.md), [season switching](docs/season-switching.md)
- **Room controllers:** [overview](docs/room-controllers.md), [zones and schedules](docs/rrc-zones-and-schedules.md), [zone controls](docs/zone-controls.md), [zone and DHW additions](docs/zone-and-dhw-fields.md)
- **Readings:** [entities and polling](docs/entities.md), [calculated values](docs/calculated-values.md), [plant recordings](docs/recordings.md), [faults and notifications](docs/faults.md), [validity of readings](docs/reading-validity.md), [device presentation](docs/device-presentation.md), [system components](docs/system-components.md), [names and languages](docs/resource-names-and-languages.md), [translations](docs/translations.md)
- **Other devices:** [device families](docs/device-support-plan.md), [water heaters](docs/bacon-water-heaters.md), [air conditioners](docs/bacon-air-conditioners.md), [air conditioners on a PointT gateway](docs/pointt-air-conditioners.md), [air purifiers](docs/bacon-air-purifiers.md), [dehumidifiers](docs/bacon-dehumidifiers.md), [water softeners of the additional cloud](docs/bacon-water-softeners.md), [connection](docs/bacon-connection.md), [wallboxes](docs/pointt-wallboxes.md), [water softener](docs/water-softener.md), [WE800i validation](docs/water-softener-validation.md), [WDDW2 types](docs/wddw2-types.md)
- **Reliability:** [request behavior](docs/request-behavior.md), [connection recovery](docs/connection-recovery.md), [diagnostics](docs/diagnostics.md)
- **Status:** [compatibility](docs/compatibility.md), [confirmed installations](docs/confirmed-installations.md), [project status](docs/specification-status.md), [roadmap](docs/roadmap.md)
- **Maintainers:** [architecture](docs/architecture.md), [resource catalog](docs/resource-catalog.md), [resource inventory](docs/resource-inventory.md), [anonymized inventory](docs/anonymized-inventory.md), [privacy and test data](docs/privacy-and-fixtures.md), [release checks](docs/release.md)

## Development

Development setup, checks and contribution rules are in
[CONTRIBUTING.md](CONTRIBUTING.md). Contributions for additional Bosch/Buderus
installations are welcome when they follow the repository's privacy and
fixture rules.

## License and trademarks

The project is licensed under the [MIT License](LICENSE).

This is an independent community project. It is not affiliated with, endorsed
by, or supported by Bosch, Buderus, Bosch Home Comfort, or Home Assistant.
Names and trademarks are used only to describe compatibility.
