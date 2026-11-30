# Confirmed installations

This page lists the heaters on which the integration has been tested, based on
users' reports, together with the
features they confirmed. It contains only what was actually reported, worded
no more strongly than the report itself. A feature that is not listed was not
reported, which does not mean it does not work.

To add your installation, please post it in the
[0.9.x feedback discussion](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/111)
if you use a 0.9 version (let Home Assistant run for a few hours first and
attach the [diagnostics](diagnostics.md#download-diagnostics)), or in
[Share your installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81)
for any other version. Please report bugs as
[issues](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/new/choose),
and keep serial numbers, gateway IDs and account details out of your post.

Thank you to everyone who has shared their system and test results.

Last updated: 2026-11-30.

## Tested heaters

| Manufacturer | Model | Variants | Type | Controller | Gateway / internet module | Confirmed features |
|---|---|---|---|---|---|---|
| Bosch | Compress 5800i AW | CS5800iAW 12 E | air-to-water heat pump (monobloc, heating and cooling) | CR 20 RF wireless room controller | K40RF, firmware 15.00.01 | readings (cloud and local; temperatures, system pressure, starts, operating hours and energy counters compared with a second data source), refrigerant circuit readings, ventilation unit readings, battery state of the wireless room controller, local access, calculated environmental energy (0.9.2-beta.3: heating and hot water matched the reporter's own calculation to the last digit, the total equals both plus the cooling energy), the ventilation operating mode select appears and shows the same mode as the ventilation sensor (switching the mode not yet reported) |
| Bosch | Compress 6000 AWM | – | air-to-water heat pump | – | iCom IP module (iCom_Low_NSC_v1, software 04.08.02) | energy recordings (0.9.3-beta.7, reported by albinnsa: the heat produced and the electricity of yesterday, this month and this year matched the manufacturer's app to its rounding, for example 40.17 against 40.2 kWh heat and 15.07 against 15.1 kWh electricity yesterday; in a later comparison the heat of yesterday, the previous month and the previous year and the electricity of yesterday and the previous month were also close to the app, for example 7479.14 against 7479.1 kWh heat last year) |
| Bosch | Compress 7800i LW | CS7800iLW 8 F | brine-to-water heat pump | – | K40RF, firmware 15.00.01 | readings (cloud and local), brine temperatures, hot water, energy counters, compressor and electric heater power, local access |
| Buderus | Logatherm WLW176i | WLW176i-12 TP70, WLW-10 MB AR | air-to-water heat pump (monobloc) | Logamatic BC400 | MX400, K40RF | readings, heating setpoint, hot water mode, holidays, time programs (read-only), faults and notifications, energy counters, local access, operation without cloud |
| Buderus | Logatherm WLW186i | WLW186i-12 TP70, WLW186i-12 TP70 W, WLW186i-12 E | air-to-water heat pump (monobloc) | Logamatic BC400 | MX400, K40RF (including firmware 16.00.01) | readings, heating controls (including a second heating circuit; the room temperature setpoint also with firmware 16.00.01 over the cloud, 0.9.2, reported by rainers-git in discussion #81 and checked in the manufacturer's app), hot water temperature levels, time programs (read-only), hot water schedule changes (WLW186i-12 E), local access |
| Buderus | Logatherm WLW196i | WLW196i AR | air-to-water heat pump (split) | – | MX300, K30 | readings, holidays (read-only) |
| Buderus | Logatherm WLW MB AR | WLW MB-7 AR | air-to-water heat pump in a hybrid system with a Logamatic HM200.2 hybrid manager, second heat generator not stated | BC400-FO, RC220 | MX400 (K40), firmware 16.00.01 | readings over the cloud and the local access (0.9.2, reported by davehen in #150) |
| Buderus | Logamax plus GB172 | Logaplus M GB172 | gas condensing boiler, wall-hung | Logamatic RC310 | Logamatic web KM200 (iCom), MX400 (K40RF, firmware 15.00.01) | readings (cloud and local), local access with the KM200 (0.9.3-beta.5, reported by gejomo in discussion #81), boost and changed temperatures (0.9.2, reported by Elinea73 in discussion #81 and checked in the manufacturer's app) |
| Buderus | Logamax plus GB172i.2 | WLW MB 5 AR (heat pump) | hybrid system (gas condensing boiler, air-to-water heat pump, HYC25 hybrid module) | – | MX300 | readings, hybrid control strategy and energy prices (read-only), writing the electricity price (0.9.2, reported by markoox in #138: the read-back and the manufacturer's app show the written price; the strategy *Cost optimized* is read correctly; the feed-in tariff was not tested), performance factor since commissioning (0.9.3-beta.4: 3.01, matching the reporter's own calculation of about 3.0), outdoor unit with its software version, the heat pump's own heat and compressor electricity per period (reported as plausible) and the active heat source as a translated state (0.9.3-beta.7), calculated environmental energy (0.9.3-beta.8: 1,738 kWh, exactly the heat pump's own heat minus its compressor electricity, 2,608 − 870 kWh), the boiler's heat sensors named after the boiler, compressor power over the cloud (0.9.3-beta.8: 15 W with the heat pump in standby; a value while it runs was not yet reported) |
| Buderus | Logamax plus GBH192i.2 | GBH192i.2-25 H | gas condensing boiler, wall-hung | – | MX300 | readings, energy counters, hot water, faults, holidays (read-only) |
| Buderus | Logano plus GB212 | GB212-22 H | gas condensing boiler, floor-standing | Logamatic TC100.2 (five zones) | built-in Wi-Fi, firmware 05.04.00 | readings, faults and notifications, firmware check, start counter (total), room controller zones (setpoints, modes, schedule selection, temporary setpoint, switch point editing, advance to the next switch point, open window detection, absences), hot water mode, boost, away mode, radiator thermostats |
| Buderus | Logano G125 BE | G125 BE ECO-21 | oil boiler with burner | – | – | start counter (with the reporter's own fix) |
| Junkers | Supraeco T | STM 120-2 | brine-to-water heat pump | HPC400 | iCom gateway (iCom_Low_NSC_v1), firmware 04.08.02 | basic readings over the cloud, local access (0.9.3-beta.8, reported by oliw78 in #157 as looking good so far, after the private password had been set on the gateway with the IVT Anywhere app) |

"–" means not stated in the report.

## Additional devices

| Manufacturer | Model | Type | Gateway / internet module | Confirmed features |
|---|---|---|---|---|
| Bosch | Air conditioners (model not stated, two units) | air conditioner | cloud account (HomeCom Easy) | availability and room temperature (0.9.3-beta.1, reported by mehball in #136: stable for two days, with the temperature staying visible) |
| Bosch | Dry 6000i | dehumidifier | cloud account | controls (reported as working, the tested functions were not listed) |
| Bosch | Power Charge 7000i S | wallbox, software 5.3.0 | cloud account | charging history (0.9.2-beta.3, reported by n42net in discussion #111: the energy of the last session and the monthly sum from the grid equal the rise of the wallbox's lifetime counter, the unit is kWh, the session times are consistent with the charging time and the time zone; the monthly solar sum showed 0.0, which is plausible without an external meter and not further verified), lifetime energy counter matches the wallbox app |
| Buderus | Logamatic web KM200 | iCom gateway of a heating system, heat generator not stated | iCom cloud access | holidays (0.9.3-beta.7, reported by CHLINDE in #149: the retest of creating holidays, including a one-day holiday, editing and deleting them and of a calendar with all five holidays taken worked, and the message that only five holidays can be added is correct) |
| Buderus | Logawater Soft WE800i | water softener | WX100, firmware 01.00.00 | readings (salt level, available soft water, flow, regeneration state, time until the next regeneration, low salt with the default threshold), holiday mode state; controls not tested |
| Buderus | Wireless room zones RT10RF/RC10RF | room thermostat zones of a heating system (up to eight zones), heat generator not stated | MX400 (K40, firmware 15.00.01) | readings, climate entities of both heating circuits (setpoint and mode of the underfloor circuit), zone climate entities (with 0.9.2-beta.2, reported to seem to work well), the child lock switch and the handling of the humidity placeholders (0.9.3-beta.1, reported by petergoris-netizen in #131) |
