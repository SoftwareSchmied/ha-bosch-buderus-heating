# Device families

This page gives an overview of the device families the integration supports
and links to their detailed descriptions. What is available on a particular
system depends on the resources its account, gateway and controller report;
missing capabilities are simply omitted.

| Family | Access | Shows | Operates | Details |
| --- | --- | --- | --- | --- |
| Heating systems with MX300/MX400 internet modules or K30/K40 Connect-Keys (K30/K40 gateways) (heat pumps, gas condensing boilers) | Cloud; K40/K40RF and iCom gateways also local (iCom also without a cloud account) | Heating circuits, hot water, heat source, energy and start counters, faults, time programs | Heating-circuit mode and setpoints, hot-water mode and extra hot water, holidays, existing time-program switch points | [Heating controls](heating-controls.md), [hot water](pointt-hot-water.md), [faults](faults.md), [holidays](holiday-periods.md) |
| Room controllers and zones (RRC 2.0 platform, for example TC100.2 and CT200) | Cloud only, no local access | Zone temperatures and states, programs; radio devices with battery low, signal and firmware | Zone mode, manual setpoint, program selection, existing switch points; nothing on radio devices | [Zone controls](zone-controls.md), [room controller zones](rrc-zones-and-schedules.md) |
| WDDW2 appliances | Cloud | Heat-source values, start counters, safety temperature | Holiday mode; water heater mode, manual temperature, boost and recirculation enabled by default; device power, safety temperature and unit system disabled by default; expected, untested | [WDDW2 types](wddw2-types.md) |
| Water softener WE800i | Cloud | Salt level, soft water, flow, regeneration | Four controls: salt warning threshold and holiday mode enabled by default, planning and starting a regeneration disabled | [Water softener](water-softener.md) |
| Water heaters (Midea/RWH) | Cloud, selected at setup | Temperatures and state | Operation mode and target temperature | [Water heaters](bacon-water-heaters.md) |
| Air conditioners (Climate Series) | Cloud, selected at setup | Temperatures and state | On/off, mode, target temperature and the fan settings the device reports | [Air conditioners](bacon-air-conditioners.md) |
| Air conditioners on a PointT gateway (device type `rac`; Midea, Sharp) | Cloud | Room temperature and state | On/off, mode, target temperature, fan, louvres, Eco, extra functions, timers and schedule settings; solar operation disabled by default; expected, untested | [Air conditioners on a PointT gateway](pointt-air-conditioners.md) |
| Air purifiers (seven families) | Cloud, selected at setup | Air quality and filter state | On/off, presets and fan levels the device reports | [Air purifiers](bacon-air-purifiers.md) |
| Dehumidifiers (Dry 4000i/6000i/8000i) | Cloud, selected at setup | Humidity and state | On/off, mode, target humidity, switching times and laundry end the device reports | [Dehumidifiers](bacon-dehumidifiers.md) |
| Water softeners (Aqua 4000 S/5000 S/8000 S, Logawater 400/500/800i, Water Softener Series) | Cloud, selected at setup | Salt level, low salt, soft water, flow, water use, regeneration | Holiday mode and salt warning threshold; days until a scheduled regeneration and starting a regeneration disabled by default; where the device declares them writable (expected, untested) | [Water softeners](bacon-water-softeners.md) |
| Wallboxes | Cloud | Charging state, energy, limiting source, external meter | Start/pause, charging current, boost, charging strategy and mode enabled by default; load management, phase limits, lock, display name, prices and solar supplement disabled by default; expected, untested on a real wallbox | [Wallboxes](pointt-wallboxes.md) |

The cloud access signs in with an account of the Bosch or Buderus app. The
local access recognises K40/K40RF gateways of Bosch, Buderus, IVT, Vulcano and
Worcester; iCom gateways work locally for every brand that uses them. See
[compatibility](compatibility.md) for the local access and its checked
firmware.

The [resource inventory](resource-inventory.md) lists every path model with its
disposition. A path appearing there does not by itself make an entity or a
control; the [resource contracts](resource-contracts.md) describe the rules.
