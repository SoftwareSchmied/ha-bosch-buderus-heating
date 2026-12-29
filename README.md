<!-- ha-marketplace:exclude-start -->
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
  <img src="https://raw.githubusercontent.com/SoftwareSchmied/ha-bosch-buderus-heating/main/docs/images/banner-light.png" width="100%" alt="Bosch/Buderus Home Comfort for Bosch, Buderus, IVT, Junkers, Nefit, Worcester, e.l.m. leblanc and Vulcano heat pumps and boilers. Six highlights: local access with fallback through K40/MX400 and iCom gateways such as the KM200; readings, controls and limits from what the gateway reports; energy and live COP with defrosts and the heat pump's recordings; schedules and holidays; safe changes checked against limits and confirmed by read-back; fault notifications, 19 languages and more than 26,000 automated tests.">
</picture>

<a href="https://softwareschmied.github.io/ha-bosch-buderus-heating/use/dashboards/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/SoftwareSchmied/ha-bosch-buderus-heating/main/docs/images/gallery-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/SoftwareSchmied/ha-bosch-buderus-heating/main/docs/images/gallery-light.png">
    <img src="https://raw.githubusercontent.com/SoftwareSchmied/ha-bosch-buderus-heating/main/docs/images/gallery-light.png" width="100%" alt="Four dashboard screenshots: a live heat pump schematic with values at every measuring point and live COP; a timeline of compressor, pumps, valves and defrosts above a flow and return chart; a thermostat card with tiles for operating mode, season mode, hot water and holidays; daily heat produced and electricity used with live COP and performance factors.">
  </picture>
</a>

<sub>From my own dashboard: two standard Home Assistant cards and two cards of my own, all built on this integration's entities. More in <a href="https://softwareschmied.github.io/ha-bosch-buderus-heating/use/dashboards/">dashboards</a>.</sub>

## Supported systems

**Sign in with the app you already use** – or use the local access alone:

| Your app | Brands | Choose at setup |
|---|---|---|
| MyBuderus, MyMode | Buderus | [Buderus](https://softwareschmied.github.io/ha-bosch-buderus-heating/get-started/sign-in/) |
| HomeCom Easy, EasyControl | Bosch, Junkers, Nefit, Worcester, Vulcano, e.l.m. leblanc | [Bosch](https://softwareschmied.github.io/ha-bosch-buderus-heating/get-started/sign-in/) |
| IVT Anywhere II | IVT | [Bosch](https://softwareschmied.github.io/ha-bosch-buderus-heating/get-started/sign-in/) |
| no app account | any brand with an iCom or K40/K40RF gateway | [Local access only](https://softwareschmied.github.io/ha-bosch-buderus-heating/local/) |

**What works on which gateway:**

| Gateway or device | Cloud | Local readings | Local changes | Without a cloud account |
|---|:---:|:---:|:---:|:---:|
| [**K40/K40RF**](https://softwareschmied.github.io/ha-bosch-buderus-heating/systems/mx400-k40/) – MX400 internet module, K40 RF Connect-Key | ✅ | ✅ | via the cloud | ✅ readings |
| [**iCom**](https://softwareschmied.github.io/ha-bosch-buderus-heating/systems/km200-icom/) – KM200, KM100, KM50, IP inside, MB LAN 2/LANi, IVT/Bosch IP module | ✅ | ✅ | ✅ | ✅ |
| [**K30/K30RF**](https://softwareschmied.github.io/ha-bosch-buderus-heating/systems/mx300-k30/) – MX300 internet module, K30 RF Connect-Key | ✅ | – | – | – |
| [**K21/K21RF**](https://softwareschmied.github.io/ha-bosch-buderus-heating/systems/mx300-k30/#what-about-the-mx210-and-mx220-k21k21rf) – MX210/MX220 internet module, K21 Connect-Key | ✅ | – | – | – |
| [**Room controllers**](https://softwareschmied.github.io/ha-bosch-buderus-heating/systems/room-controllers/) – TC100.2, EasyControl CT200 | ✅ | – | – | – |
| [**Wallboxes**](https://softwareschmied.github.io/ha-bosch-buderus-heating/systems/wallboxes/) – Power Charge 7000i S | ✅ | – | – | – |
| [**Air conditioners and air care**](https://softwareschmied.github.io/ha-bosch-buderus-heating/systems/more-devices/) – air conditioners, dehumidifiers, air purifiers | ✅ | – | – | – |
| [**Water**](https://softwareschmied.github.io/ha-bosch-buderus-heating/systems/more-devices/) – water heaters, WE800i and other water softeners | ✅ | – | – | – |

<sub>Local access on K40/K40RF needs gateway firmware 15.00.01 or newer.</sub>

**Running on, among others:** Buderus Logatherm WLW176i, WLW186i, WLW196i and WLW MB AR · Bosch Compress 5800i AW, 6000 AWM and 7800i LW · Junkers Supraeco T · Buderus Logamax plus GB172, GB172i.2 and GBH192i.2 · Logano plus GB212 – see [confirmed installations](https://softwareschmied.github.io/ha-bosch-buderus-heating/systems/confirmed-installations/).

## Install

**1. Install** it from the Marketplace (Home Assistant 2026.11 or newer). On Home Assistant 2026.5 to 2026.10, install it from [HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=SoftwareSchmied&repository=ha-bosch-buderus-heating&category=integration).

<!-- ha-marketplace:exclude-start -->
[![Open this repository in the Marketplace of your Home Assistant.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=SoftwareSchmied&repository=ha-bosch-buderus-heating&category=integration)

<!-- ha-marketplace:exclude-end -->
**2. Add it:** Settings → Devices & services → Add integration → **Bosch/Buderus**.

[![Add the integration to your Home Assistant.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=bosch_buderus_heating)

**3. Connect:** choose *Cloud access*, *Cloud and local access* or *Local access only* and sign in with the SingleKey ID of your app. Home Assistant never sees that password.

**Which access?** The app account (SingleKey ID) works with every gateway and device of the app, the Open Web API with a key of your own serves K30/K30RF and K40/K40RF gateways, and the local access reads K40/K40RF and iCom gateways in your home network. Three questions help you choose: [which access suits me?](https://softwareschmied.github.io/ha-bosch-buderus-heating/get-started/choose-access/)

Every step with screenshots: [setup guide](https://softwareschmied.github.io/ha-bosch-buderus-heating/get-started/install/). Updating from 0.8.x? Make a full backup first – see [updating](https://softwareschmied.github.io/ha-bosch-buderus-heating/get-started/updating/).

## Documentation

<table>
  <tr><td><a href="https://softwareschmied.github.io/ha-bosch-buderus-heating/get-started/install/">Get started</a> – install, sign in, choose the connection</td><td><a href="https://softwareschmied.github.io/ha-bosch-buderus-heating/systems/">Your system</a> – one page per gateway, controller and device</td></tr>
  <tr><td><a href="https://softwareschmied.github.io/ha-bosch-buderus-heating/local/">Local access</a> – K40/K40RF and iCom in your home network</td><td><a href="https://softwareschmied.github.io/ha-bosch-buderus-heating/energy/cop/">Energy and COP</a> – calculated values, recordings, defrosts</td></tr>
  <tr><td><a href="https://softwareschmied.github.io/ha-bosch-buderus-heating/use/heating/">Everyday use</a> – heating, hot water, schedules, holidays</td><td><a href="https://softwareschmied.github.io/ha-bosch-buderus-heating/help/faq/">Help</a> – FAQ, troubleshooting, faults, diagnostics</td></tr>
</table>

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
