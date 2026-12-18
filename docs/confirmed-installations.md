# Confirmed installations

This page lists the heaters on which the integration has been tested, based on
users' reports, together with the features they confirmed. It contains only what
was actually reported, worded no more strongly than the report itself. A feature
that is not listed was not reported, which does not mean it does not work.

Each table gives a short overview. The details below it list every confirmed
feature and where it was reported.

To add your installation, please post it in the
[0.9.x feedback discussion](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/111)
if you use a 0.9 version (let Home Assistant run for a few hours first and
attach the [diagnostics](diagnostics.md#download-diagnostics)), or in
[Share your installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81)
for any other version. Please report bugs as
[issues](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/new/choose),
and keep serial numbers, gateway IDs and account details out of your post.

Thank you to everyone who has shared their system and test results.

Last updated: 2026-12-18.

## Tested heaters

| Model | Type | Controller | Gateway | Confirmed |
|---|---|---|---|---|
| [Bosch Compress 5800i AW](#bosch-compress-5800i-aw) | air-to-water heat pump | CR 20 RF | K40RF | readings, local access, energy, ventilation |
| [Bosch Compress 6000 AWM](#bosch-compress-6000-awm) | air-to-water heat pump | – | iCom IP module | energy recordings |
| [Bosch Compress 6800i AW](#bosch-compress-6800i-aw) | air-to-water heat pump | UI 800 | K40RF | readings, local access, silent mode, temperatures |
| [Bosch Compress 7800i LW](#bosch-compress-7800i-lw) | brine-to-water heat pump | – | K40RF | readings, local access, energy |
| [Bosch boiler with UI 800 (model not stated)](#bosch-boiler-with-ui-800) | boiler | UI 800 | K30RF | readings of two heating circuits |
| [Bosch heating system with K40RF (model not stated)](#bosch-heating-system-with-k40rf) | – | – | K40RF | local access |
| [Buderus Logatherm WLW176i](#buderus-logatherm-wlw176i) | air-to-water heat pump | BC400 | MX400 (K40RF) | readings, controls, faults, operation without cloud |
| [Buderus Logatherm WLW186i](#buderus-logatherm-wlw186i) | air-to-water heat pump | BC400 | MX400 (K40RF) | readings, heating and hot water controls, local access |
| [Buderus Logatherm WLW196i](#buderus-logatherm-wlw196i) | air-to-water heat pump | – | MX300 (K30) | readings, holidays, dew point |
| [Buderus Logatherm WLW MB AR](#buderus-logatherm-wlw-mb-ar) | heat pump in a hybrid system | BC400-FO, RC220 | MX400 (K40) | readings, local access |
| [Buderus Logamax plus GB172](#buderus-logamax-plus-gb172) | gas condensing boiler | RC310 | KM200, MX400 (K40RF) | readings, local access, boost, temperatures |
| [Buderus Logamax plus GB172i.2](#buderus-logamax-plus-gb172i2) | hybrid system | – | MX300 | readings, hybrid prices, energy |
| [Buderus Logamax GB192](#buderus-logamax-gb192) | gas condensing boiler | RC310 | KM100 | cloud and local access, outdoor temperature, time programs |
| [Buderus Logamax plus GBH192i.2](#buderus-logamax-plus-gbh192i2) | gas condensing boiler | – | MX300 | readings, energy, hot water, faults |
| [Buderus Logano plus GB212](#buderus-logano-plus-gb212) | gas condensing boiler | TC100.2, RC310 | built-in Wi-Fi, KM200 | readings, zones, hot water, local access |
| [Buderus Logano G125 BE](#buderus-logano-g125-be) | oil boiler | – | KM200 | start counter, holidays |
| [Buderus gas appliance (model not stated)](#buderus-gas-appliance) | gas appliance | – | cloud account | current power |
| [Buderus gas boiler with MC110 (model not stated)](#buderus-gas-boiler-with-mc110) | gas boiler | – | iCom gateway | readings, local access, hot water, energy |
| [Buderus gas condensing boiler with solar (model not stated)](#buderus-gas-condensing-boiler-with-solar) | gas condensing boiler | – | MX300 (K30) | solar circuit readings |
| [Buderus heat pump with MX400 (model not stated)](#buderus-heat-pump-with-mx400) | heat pump | – | MX400 (K40) | readings and controls of two heating circuits, hot water |
| [Buderus heating system with MX300 (model not stated)](#buderus-heating-system-with-mx300) | – | – | MX300 (K30) | readings of two heating circuits |
| [Buderus heating system with MX400 (model not stated)](#buderus-heating-system-with-mx400) | – | – | MX400 (K40RF) | local access, cloud access |
| [Buderus heating system (model and gateway not stated)](#buderus-heating-system-gateway-not-stated) | – | – | – | cloud sign-in |
| [IVT Geo 600](#ivt-geo-600) | brine-to-water heat pump | – | K40RF | local access, readings |
| [Junkers Supraeco T](#junkers-supraeco-t) | brine-to-water heat pump | HPC400 | iCom gateway | readings, local access |
| [Heat pump (manufacturer and model not stated)](#heat-pump-manufacturer-not-stated) | heat pump | – | – | fault notifications |

"–" means not stated in the report.

### Bosch Compress 5800i AW

- **Variants:** CS5800iAW 12 E, outdoor unit AW 12 OR-T
- **Type:** air-to-water heat pump (monobloc, heating and cooling)
- **Controller:** CR 20 RF wireless room controller
- **Gateway:** K40RF, firmware 15.00.01
- **Confirmed:** readings (cloud and local; temperatures, system pressure,
  starts, operating hours and energy counters compared with a second data
  source), refrigerant circuit readings, ventilation unit readings (Vent 5000 C),
  battery state of the wireless room controller, local access, calculated
  environmental energy (heating and hot water matched the reporter's own
  calculation to the last digit, the total equals both plus the cooling
  energy), the ventilation operating mode select appears and shows the same
  mode as the ventilation sensor (switching the mode not yet reported)
- **Also reported:** energy counters with the outdoor unit AW 12 OR-T (reported
  by michote in #161)

### Bosch Compress 6000 AWM

- **Type:** air-to-water heat pump
- **Gateway:** iCom IP module (iCom_Low_NSC_v1, software 04.08.02)
- **Confirmed:** energy recordings (reported by albinnsa: the heat produced and
  the electricity of yesterday, this month and this year matched the
  manufacturer's app to its rounding, for example 40.17 against 40.2 kWh heat
  and 15.07 against 15.1 kWh electricity yesterday; in a later comparison the
  heat of yesterday, the previous month and the previous year and the
  electricity of yesterday and the previous month were also close to the app,
  for example 7479.14 against 7479.1 kWh heat last year)

### Bosch Compress 6800i AW

- **Variants:** CS6800iAW 12 E with outdoor unit AW 7 OR, CS6800iAW 12 M with
  outdoor unit AW 12 OR-T
- **Type:** air-to-water heat pump
- **Controller:** UI 800
- **Gateway:** K40RF, firmware 15.00.01 and 16.00.01
- **Confirmed:** readings over the cloud and the local access, the silent mode
  and changed temperatures, checked in the manufacturer's app (reported by
  chuaatsenior in discussion #111; with firmware 16.00.01 the gateway offers
  only the silent mode switch, no longer its power reduction and its start and
  stop times); readings over the local access (reported by T4s-H4g in #169)

### Bosch Compress 7800i LW

- **Variants:** CS7800iLW 8 F
- **Type:** brine-to-water heat pump
- **Gateway:** K40RF, firmware 15.00.01
- **Confirmed:** readings (cloud and local), brine temperatures, hot water,
  energy counters, compressor and electric heater power, local access

### Bosch boiler with UI 800

- **Variants:** model not stated, with an MM200 mixing module and two heating
  circuits
- **Type:** boiler (no heat pump), fuel not stated
- **Controller:** UI 800
- **Gateway:** K30RF, firmware 15.00.01
- **Confirmed:** readings of both heating circuits over the cloud, among them
  the target temperature, which follows the setback of the time program
  (16 °C at night), and the active time program (reported by streichch in
  #155; why the second circuit returns to its comfort level before the time
  program does is still being checked)

### Bosch heating system with K40RF

- **Variants:** model not stated
- **Gateway:** K40RF, firmware 15.00.01, with a HomeCom Easy cloud account
- **Confirmed:** local access set up and read locally (reported by
  disintegr8te in #139, at first with the reporter's own fix for a module
  without a serial number; the integration has taken over that fix, a check
  without the own fix was not reported)

### Buderus Logatherm WLW176i

- **Variants:** WLW176i-12 TP70, outdoor unit WLW-10 MB AR
- **Type:** air-to-water heat pump (monobloc)
- **Controller:** Logamatic BC400
- **Gateway:** MX400 (K40RF)
- **Confirmed:** readings, heating setpoint, hot water mode, holidays, time
  programs (read-only), faults and notifications, energy counters, local
  access, operation without cloud

### Buderus Logatherm WLW186i

- **Variants:** WLW186i-12 TP70, WLW186i-12 TP70 W, WLW186i-12 E
- **Type:** air-to-water heat pump (monobloc)
- **Controller:** Logamatic BC400, also with an RC120 RF room controller
- **Gateway:** MX400 (K40RF), also with firmware 16.00.01
- **Confirmed:** readings, heating controls (including a second heating
  circuit; the room temperature setpoint also with firmware 16.00.01 over the
  cloud, reported by rainers-git in discussion #81 and checked in the
  manufacturer's app), hot water temperature levels, time programs
  (read-only), hot water schedule changes (WLW186i-12 E), local access
- **Also reported:** local access only, with an RC120 RF room controller
  (reported by lalavtata-rgb in #168)

### Buderus Logatherm WLW196i

- **Variants:** WLW196i AR
- **Type:** air-to-water heat pump (split)
- **Gateway:** MX300 (K30)
- **Confirmed:** readings, holidays (read-only), the calculated dew point of the
  heating circuit (reported by haddung in #17: it matched the reporter's own
  calculation)

### Buderus Logatherm WLW MB AR

- **Variants:** WLW MB-7 AR
- **Type:** air-to-water heat pump in a hybrid system with a Logamatic HM200.2
  hybrid manager, second heat generator not stated
- **Controller:** BC400-FO, RC220
- **Gateway:** MX400 (K40), firmware 16.00.01
- **Confirmed:** readings over the cloud and the local access (reported by
  davehen in #150)

### Buderus Logamax plus GB172

- **Variants:** Logaplus M GB172
- **Type:** gas condensing boiler, wall-hung
- **Controller:** Logamatic RC310
- **Gateway:** Logamatic web KM200 (iCom), MX400 (K40RF, firmware 15.00.01)
- **Confirmed:** readings (cloud and local), local access with the KM200
  (reported by gejomo in discussion #81), boost and changed temperatures
  (reported by Elinea73 in discussion #81 and checked in the manufacturer's
  app)
- **Also reported:** the local access with the KM200 without the cloud: heating
  circuit, temperatures, modulation, power and operating hours (reported by
  Chrissieoda in #146)

### Buderus Logamax plus GB172i.2

- **Variants:** heat pump WLW MB 5 AR
- **Type:** hybrid system (gas condensing boiler, air-to-water heat pump,
  HYC25 hybrid module)
- **Gateway:** MX300
- **Confirmed:** readings, hybrid control strategy and energy prices
  (read-only), writing the electricity price (reported by markoox in #138: the
  read-back and the manufacturer's app show the written price; the strategy
  *Cost optimized* is read correctly; the feed-in tariff was not tested),
  performance factor since commissioning (3.01, matching the reporter's own
  calculation of about 3.0), outdoor unit with its software version, the heat
  pump's own heat and compressor electricity per period (reported as
  plausible) and the active heat source as a translated state, calculated
  environmental energy (1,738 kWh, exactly the heat pump's own heat minus its
  compressor electricity, 2,608 − 870 kWh), the boiler's heat sensors named
  after the boiler, compressor power over the cloud (15 W with the heat pump in
  standby; a value while it runs was not yet reported)

### Buderus Logamax GB192

- **Variants:** GB192-15 iT150 H V2
- **Type:** gas condensing boiler
- **Controller:** Logamatic RC310
- **Gateway:** KM100 (iCom, iCom_Low_NSC_v1), firmware 04.08.02
- **Confirmed:** cloud and local access connected, gateway and heat generator
  detected, outdoor temperature and heating time programs; most boiler,
  heating circuit and hot water readings stayed unavailable (reported by
  diverjb in discussion #111; the cause has not been found yet)

### Buderus Logamax plus GBH192i.2

- **Variants:** GBH192i.2-25 H
- **Type:** gas condensing boiler, wall-hung
- **Gateway:** MX300
- **Confirmed:** readings, energy counters, hot water, faults, holidays
  (read-only)

### Buderus Logano plus GB212

- **Variants:** GB212-22 H, GB212-22
- **Type:** gas condensing boiler, floor-standing
- **Controller:** Logamatic TC100.2 (five zones); RC310
- **Gateway:** built-in Wi-Fi of the TC100.2, firmware 05.04.00; Logamatic web
  KM200 (iCom), firmware 04.08.02
- **Confirmed with the TC100.2:** readings, faults and notifications, firmware
  check, start counter (total), room controller zones (setpoints, modes,
  schedule selection, temporary setpoint, advance to the next switch point,
  open window detection, absences), hot water mode, boost, away mode, radiator
  thermostats
- **Confirmed with the RC310 and the KM200:** readings over the local access
  without the cloud, for example boiler output, burner modulation and state,
  supply temperatures and hot water temperature (reported by p75hr7g7ys-art in
  #166)

### Buderus Logano G125 BE

- **Variants:** G125 BE ECO-21
- **Type:** oil boiler with burner
- **Gateway:** Logamatic web KM200 (iCom), iCom cloud access
- **Confirmed:** start counter (with the reporter's own fix), holidays
  (reported by CHLINDE in #149: the retest of creating holidays, including a
  one-day holiday, editing and deleting them and of a calendar with all five
  holidays taken worked, and the message that only five holidays can be added
  is correct)

### Buderus gas appliance

- **Variants:** model not stated
- **Type:** gas appliance, without a gas or electricity counter
- **Gateway:** cloud account (MyBuderus)
- **Confirmed:** current power over the cloud (reported by flame4ever in #107)

### Buderus gas boiler with MC110

- **Variants:** model not stated, Logamatic MC110 boiler control
- **Type:** gas boiler
- **Gateway:** iCom gateway (iCom_Low_NSC_v1), firmware 04.08.02
- **Confirmed:** cloud and local access at the same time, hot water control,
  energy history and its hourly values in the long-term statistics, with
  separate statistics for heating, hot water and the total (reported by
  rainerblum in #179; the completeness of the history was still being checked)

### Buderus gas condensing boiler with solar

- **Variants:** model not stated, with solar thermal
- **Type:** gas condensing boiler
- **Gateway:** MX300 (K30)
- **Confirmed:** solar circuit readings (collector temperature, cylinder bottom
  temperature, maximum cylinder temperature, maximum temperature reached, pump
  modulation, solar yield), still there after restarts (reported by ph15ch in
  #48)

### Buderus heat pump with MX400

- **Variants:** model not stated, with an auxiliary heater and two heating
  circuits
- **Type:** heat pump
- **Gateway:** MX400 (K40)
- **Confirmed:** readings and controls of both heating circuits (changes
  checked in the Buderus app), the hot water temperatures of the different
  modes shown and adjustable, used in automations (reported by
  derderimmerlacht in #23)

### Buderus heating system with MX300

- **Variants:** model not stated
- **Gateway:** MX300 (K30), firmware 15.00.01
- **Confirmed:** both heating circuits with their names, their target in
  automatic mode and their state, day and night temperatures as on the
  controller (reported by markus1783 in #130); room temperature and setpoints
  of heating circuit 1 over the cloud (reported by ckundel2008 in #162)

### Buderus heating system with MX400

- **Variants:** model not stated
- **Gateway:** MX400 (K40RF), partly with firmware 16.00.01
- **Confirmed:** the local access with firmware 16.00.01, after the gateway
  had been restarted following its firmware update (reported by mslacken in
  #177); set up over the cloud, with the heating circuit entities (reported by
  dgsh1000 in discussion #111); a setup with the local access only, with
  firmware 16; whether it ran was not reported (reported by yf86jtggjp-stack
  in #147)

### Buderus heating system, gateway not stated

- **Variants:** model not stated, two installations
- **Confirmed:** the sign-in over the cloud (reported by xmaka in #127), the
  sign-in and its renewal (reported by Coleslav in #49)

### IVT Geo 600

- **Variants:** Geo 612C
- **Type:** brine-to-water heat pump
- **Gateway:** K40RF, firmware 15.00.01
- **Confirmed:** setup and readings over the local access (reported by stalar
  in #132, with diagnostics in discussion #81)

### Junkers Supraeco T

- **Variants:** STM 120-2
- **Type:** brine-to-water heat pump
- **Controller:** HPC400
- **Gateway:** iCom gateway (iCom_Low_NSC_v1), firmware 04.08.02
- **Confirmed:** basic readings over the cloud, local access (reported by
  oliw78 in #157 as looking good so far, after the private password had been
  set on the gateway with the IVT Anywhere app)

### Heat pump, manufacturer not stated

- **Type:** heat pump, manufacturer and model not stated
- **Confirmed:** a fault notification with its fault codes and explanations
  (reported by ColinFinck in discussion #120)

## Additional devices

| Model | Type | Gateway | Confirmed |
|---|---|---|---|
| [Bosch Air conditioners](#bosch-air-conditioners) | air conditioner | cloud account | availability, room temperature |
| [Bosch Dry 6000i](#bosch-dry-6000i) | dehumidifier | cloud account | controls |
| [Bosch Power Charge 7000i S](#bosch-power-charge-7000i-s) | wallbox | cloud account | charging history, energy counter |
| [Buderus Logawater Soft WE800i](#buderus-logawater-soft-we800i) | water softener | WX100 | readings, holiday mode state |
| [Buderus Wireless room zones RT10RF/RC10RF](#buderus-wireless-room-zones-rt10rfrc10rf) | room thermostat zones | MX400 (K40) | readings, zone climate, child lock |
| [IVT Aero 807 I](#ivt-aero-807-i) | air-to-air heat pump | cloud account | sign-in, detection, schedules |

### Bosch air conditioners

- **Model:** not stated, two units
- **Gateway:** cloud account (HomeCom Easy)
- **Confirmed:** availability and room temperature (reported by mehball in
  #136: stable for two days, with the temperature staying visible)

### Bosch Dry 6000i

- **Type:** dehumidifier
- **Gateway:** cloud account
- **Confirmed:** controls (reported as working, the tested functions were not
  listed)

### Bosch Power Charge 7000i S

- **Type:** wallbox, software 5.3.0
- **Gateway:** cloud account
- **Confirmed:** charging history (reported by n42net in discussion #111: the
  energy of the last session and the monthly sum from the grid equal the rise
  of the wallbox's lifetime counter, the unit is kWh, the session times are
  consistent with the charging time and the time zone; the monthly solar sum
  showed 0.0, which is plausible without an external meter and not further
  verified), lifetime energy counter matches the wallbox app

### Buderus Logawater Soft WE800i

- **Type:** water softener
- **Gateway:** WX100, firmware 01.00.00
- **Confirmed:** readings (salt level, available soft water, flow, regeneration
  state, time until the next regeneration, low salt with the default
  threshold), holiday mode state; controls not tested

### Buderus wireless room zones RT10RF/RC10RF

- **Type:** room thermostat zones of a heating system (up to eight zones), heat
  generator not stated
- **Gateway:** MX400 (K40, firmware 15.00.01)
- **Confirmed:** readings, climate entities of both heating circuits (setpoint
  and mode of the underfloor circuit), zone climate entities (reported to seem
  to work well), the child lock switch and the handling of the humidity
  placeholders (reported by petergoris-netizen in #131)

### IVT Aero 807 I

- **Model:** two units, one of them stated as Aero 807 I
- **Type:** air-to-air heat pump
- **Gateway:** cloud account
- **Confirmed:** sign-in and detection of both units, their schedules read
  (reported by vvyfvybtj6-sys in #187); readings and controls under test
