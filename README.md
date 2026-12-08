<!-- ha-marketplace:exclude-start -->
<p align="center">
  <img src="https://raw.githubusercontent.com/SoftwareSchmied/ha-bosch-buderus-heating/main/custom_components/bosch_buderus_heating/brand/icon.png" width="112" height="112" alt="Bosch/Buderus Home Comfort icon">
</p>

<h1 align="center">Bosch/Buderus Home Comfort</h1>

<p align="center">
  <strong>Heat pumps, boilers and hot water from Bosch, Buderus, IVT, Junkers, Nefit, Worcester, e.l.m. leblanc and Vulcano in Home Assistant – through the cloud and locally in your home network.</strong>
</p>

<p align="center">
  <a href="https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/releases/latest"><img src="https://img.shields.io/github/v/release/SoftwareSchmied/ha-bosch-buderus-heating?label=version" alt="Latest version"></a>
  <a href="https://github.com/hacs/default/pull/10040"><img src="https://img.shields.io/badge/Marketplace-default-41BDF5" alt="In the default catalog of the Marketplace"></a>
  <img src="https://img.shields.io/badge/Home%20Assistant-2026.5%2B-18BCF2" alt="Home Assistant 2026.5 or newer">
  <a href="https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/actions/workflows/ci.yml"><img src="https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT License"></a>
</p>

<p align="center">
  <a href="https://my.home-assistant.io/redirect/marketplace_repository/?owner=SoftwareSchmied&amp;repository=ha-bosch-buderus-heating&amp;category=integration"><img src="https://my.home-assistant.io/badges/marketplace_repository.svg" alt="Open this repository in the Marketplace of your Home Assistant"></a>
</p>

<p align="center">
  <a href="https://softwareschmied.github.io/ha-bosch-buderus-heating/"><b>Documentation</b></a> ·
  <a href="#supported-systems">Supported systems</a> ·
  <a href="https://softwareschmied.github.io/ha-bosch-buderus-heating/help/faq/">FAQ</a> ·
  <a href="https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions">Discussions</a> ·
  <a href="https://softwareschmied.github.io/ha-bosch-buderus-heating/de/">Deutsch</a>
</p>
<!-- ha-marketplace:exclude-end -->

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/SoftwareSchmied/ha-bosch-buderus-heating/main/docs/images/banner-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/SoftwareSchmied/ha-bosch-buderus-heating/main/docs/images/banner-light.png">
  <img src="https://raw.githubusercontent.com/SoftwareSchmied/ha-bosch-buderus-heating/main/docs/images/banner-light.png" width="100%" alt="Bosch/Buderus Home Comfort for Bosch, Buderus, IVT, Junkers, Nefit, Worcester, e.l.m. leblanc and Vulcano. Six highlights: local access with fallback through K40/MX400 and iCom gateways such as the KM200; readings, controls and limits from what the gateway reports; energy and live COP with defrosts and the heat pump's recordings; schedules and holidays; safe changes checked against limits and confirmed by read-back; fault notifications, 19 languages and more than 26,000 automated tests.">
</picture>

- **Local, with fallback** – K40/MX400 and iCom gateways (KM200 …) in your home network – keeps running when the cloud is down.
- **Finds what your system has** – Readings, controls and limits come from what your gateway reports.
- **Energy and COP** – Live COP, defrosts and the heat pump's own recordings as statistics.
- **Schedules and holidays** – Programs with switch points, holidays in a calendar.
- **Safe changes** – Checked against limits, sent once, confirmed by read-back.
- **Built to be relied on** – Fault notifications, 19 languages, 26,000+ automated tests.

<table>
  <tr>
    <td align="center" width="50%">
      <a href="docs/images/hydraulic.png"><img src="docs/images/hydraulic.png" width="380" alt="Live heat pump schematic with outdoor unit, indoor unit, hot water cylinder, measured values at each sensor and live COP"></a><br>
      <sub>Live values at every measuring point</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/images/timeline.png"><img src="docs/images/timeline.png" width="380" alt="6-hour timeline of compressor, pumps and valves with two defrosts, above a flow and return temperature chart"></a><br>
      <sub>Compressor, pumps, valves and defrosts over time</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/images/controls.png"><img src="docs/images/controls.png" width="380" alt="Thermostat card for heating circuit 1 next to tiles for operating mode, season mode, maximum flow temperature, hot water mode and holiday status"></a><br>
      <sub>Heating, hot water and holidays from Home Assistant</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/images/energy.png"><img src="docs/images/energy.png" width="380" alt="Bar chart of daily heat produced and electricity used, with tiles for live COP and performance factors"></a><br>
      <sub>Energy per day, live COP and performance factors</sub>
    </td>
  </tr>
</table>

<sub>From my own dashboard: two standard Home Assistant cards and two cards of my own, all built on this integration's entities. More in <a href="https://softwareschmied.github.io/ha-bosch-buderus-heating/use/dashboards/">dashboards</a>.</sub>

## Supported systems

**Sign in with the app you already use** – or use the local access alone:

| Your app | Brands | Choose at setup |
|---|---|---|
| MyBuderus, MyMode | Buderus | Buderus |
| HomeCom Easy, EasyControl | Bosch, Junkers, Nefit, Worcester, Vulcano, e.l.m. leblanc | Bosch |
| IVT Anywhere II | IVT | Bosch |
| no app account | any brand with an iCom or K40/K40RF gateway | Local access only |

**What works on which gateway:**

| Gateway | Cloud | Local readings | Local changes | Without a cloud account |
|---|:---:|:---:|:---:|:---:|
| **K40/K40RF** – MX400 internet module, K40 RF Connect-Key | ✅ | ✅ | via the cloud | ✅ readings |
| **iCom** – KM200, KM100, KM50, IP inside, MB LAN 2/LANi, IVT/Bosch IP module | ✅ | ✅ | ✅ | ✅ |
| **K30/K30RF** – MX300 internet module, K30 RF Connect-Key | ✅ | – | – | – |
| **Room controllers** – TC100.2, CT200¹ | ✅ | – | – | – |
| **More devices** – wallboxes, air conditioners, dehumidifiers, air purifiers, water heaters, WE800i water softener | ✅ | – | – | – |

<sub>Local access on K40/K40RF needs gateway firmware 15.00.01 or newer. ¹ The CT200 is built in; I would be glad about a first report from a real system.</sub>

**Running on, among others:** Buderus Logatherm WLW176i, WLW186i, WLW196i and WLW MB AR · Bosch Compress 5800i AW, 6000 AWM and 7800i LW · Junkers Supraeco T · Buderus Logamax plus GB172, GB172i.2 and GBH192i.2 · Logano plus GB212 – see [confirmed installations](https://softwareschmied.github.io/ha-bosch-buderus-heating/systems/confirmed-installations/).

## Install

<!-- ha-marketplace:exclude-start -->
[![Open this repository in the Marketplace of your Home Assistant.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=SoftwareSchmied&repository=ha-bosch-buderus-heating&category=integration)
[![Open this repository in HACS (Home Assistant 2026.5 to 2026.10).](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=SoftwareSchmied&repository=ha-bosch-buderus-heating&category=integration)

<!-- ha-marketplace:exclude-end -->
1. **Install** it from the Marketplace (Home Assistant 2026.11 or newer) or from HACS (2026.5 to 2026.10).
2. **Add it:** Settings → Devices & services → Add integration → **Bosch/Buderus**.
3. **Connect:** choose *Cloud access*, *Cloud and local access* or *Local access only* and sign in with the SingleKey ID of your app. Home Assistant never sees that password.

[![Add the integration to your Home Assistant.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=bosch_buderus_heating)

Every step with screenshots: [setup guide](https://softwareschmied.github.io/ha-bosch-buderus-heating/get-started/install/). Updating from 0.8.x? Make a full backup first – see [updating](https://softwareschmied.github.io/ha-bosch-buderus-heating/get-started/updating/).

## Documentation

| | |
|---|---|
| [Get started](https://softwareschmied.github.io/ha-bosch-buderus-heating/get-started/install/) – install, sign in, choose the connection | [Your system](https://softwareschmied.github.io/ha-bosch-buderus-heating/systems/) – one page per gateway, controller and device |
| [Local access](https://softwareschmied.github.io/ha-bosch-buderus-heating/local/) – K40/K40RF and iCom in your home network | [Energy and COP](https://softwareschmied.github.io/ha-bosch-buderus-heating/energy/cop/) – calculated values, recordings, defrosts |
| [Everyday use](https://softwareschmied.github.io/ha-bosch-buderus-heating/use/heating/) – heating, hot water, schedules, holidays | [Help](https://softwareschmied.github.io/ha-bosch-buderus-heating/help/faq/) – FAQ, troubleshooting, faults, diagnostics |

The documentation is also [in German](https://softwareschmied.github.io/ha-bosch-buderus-heating/de/). What changed in each version: [release notes](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/releases) and [changelog](CHANGELOG.md).

## Works with

- [Heat Pump Hydraulic Card](https://github.com/Sturmi77/heatpump-hydraulic-card) – draws the heat pump's hydraulics with live values; preset `bosch_buderus_heating`.
- [Wärmewacht](https://github.com/waermewacht/integration) – a health check of the heat pump built on this integration's counters and temperatures.
- [Heat pump metrics](https://bosch-buderus-wp.github.io/metrics) – real performance figures of Compress and Logatherm heat pumps; owners can add their own system.

## Help and feedback

- **Questions:** [Questions and help](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/categories/questions-and-help) – English is preferred, German is fine too.
- **Your system:** tell me about it in [Share your installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81).
- **Bugs:** open an [issue](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/new/choose) and attach the diagnostics of the entry ([how](https://softwareschmied.github.io/ha-bosch-buderus-heating/help/diagnostics/)).
- **Security:** report privately via [security advisories](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/security/advisories/new).

⭐ If the integration helps you, a star on GitHub helps other owners find it.

## Contributing

Code, translations and reports from your system are welcome – see [CONTRIBUTING.md](CONTRIBUTING.md) and the [developer documentation](docs/README.md).

## License and trademarks

MIT License. An independent community project, not affiliated with or endorsed by Bosch, Buderus, Bosch Home Comfort or Home Assistant. Names and trademarks are used only to describe compatibility.
