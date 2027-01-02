# PointT resource catalog

This catalog describes all 94 resources discovered on the first physical K40
profile on August 15, 2026. It contains no values read from the system, serial
numbers, network data, or other personal identifiers.

The Home Assistant entities currently created from these resources, including
write status and polling interval, are listed in the
[entity and polling catalog](entities.md).

This is an observed device profile, not a fixed list for every system. The
integration must discover each gateway's resource tree dynamically and must
not assume the presence of `hc1`, `dhw1`, or `hs1`.

## Sources and naming

Names and semantics are based on:

1. the PointT resource tree read from physical equipment;
2. the energy semantics verified against a CSV export and two physical
   systems;
3. observed user-facing names.

The integration uses one shared dynamic device and entity model and applies
the detected brand only for display.

Known path names are only indications of possible features. They do not prove
that a particular heating system exposes a resource. The dynamically returned resource tree and write metadata of the connected gateway
remain authoritative.

## Legend

- **Read:** suitable for a Home Assistant sensor or diagnostic value.
- **Control:** possible switch, number, or select. A writable PointT field alone
  is not sufficient for release. Every write needs value validation, a write,
  read-back, and confirmation.
- **Diagnostic:** useful for device information or support and normally
  disabled by default.
- **Internal:** required for discovery or calculation but has no separate
  entity.
- **Do not expose:** identity, network, license, time-management, or
  administrative data. These values are not exposed as entities or diagnostics
  even when technically readable.

The code additionally enforces one maturity level for each concrete path:
`observed`, `understood`, `verified`, or `write_verified`. Maturity
determines whether an entity can be exposed safely. Default activation is a
separate user-relevance decision: normal measurements, states, energy values,
and long-term values are enabled; sensitive and technical sensors and sensors
duplicating a control remain disabled. An unknown path stays `observed` and
appears only as a value-free schema in Home Assistant diagnostics. Cloud
writeability never raises maturity by itself.

## Dynamic entity groups

Root resources reference the objects that actually exist:

```text
/heatingCircuits -> hc1, hc2, ...
/dhwCircuits     -> dhw1, dhw2, ...
/heatSources     -> hs1, hs2, ...
/solarCircuits   -> sc1, sc2, ...
/ventilation     -> zone1, zone2, ...
/zones           -> zone1, zone2, ...
/devices         -> gateway-reported room-device IDs
```

Current notification discovery additionally reads `/notifications`. Optional
`/heatSources/{hs}/activefailure`, `/heatSources/{hs}/failurelist`, and
`/devices/{device}/errors` paths are probed only for component IDs obtained
from the resource tree or device list. HTTP 403 and 404 responses are treated
as unsupported capabilities and never block the remaining integration.

On the reference K40, `/notifications` returned an `errorList`. The verified
active fault 6249 contained `ccd`, `dcd`, `fc`, `orig`, and `dlv`, but no
human-readable text or timestamp. The legacy heat-source and device-error
paths returned HTTP 404. PointT therefore supplies the current active state on
this profile, while the appliance display remains the source for exact history
and device timestamps.

All entities of a gateway belong to one shared Home Assistant device, for
example **Buderus K40**. Home Assistant does not support true subgroups within a
device, so each entity name has a dynamic prefix such as **Heating circuit 1 –
Operation mode**, **Hot water – Operation mode**, or **Heat pump – Total
operating time**. Gateway and system values start with **Gateway –** and
**System –**, respectively.

No heating-circuit or hot-water entities are created if the corresponding
equipment does not exist. Additional circuits automatically receive their
actual reported number or configured name. Newly added or removed circuits are
added or marked unavailable after rediscovery. IDs come exclusively from
PointT references, never from an assumed number sequence.

In the tables, `{hc}`, `{dhw}`, `{hs}`, `{sc}`, `{zone}`, and `{device}`
represent dynamically discovered IDs. A real installation reported `hc1`,
`dhw1`, and `hs1`.
These IDs remain part of the stable entity identifier but do not create
separate Home Assistant devices.

## Holiday mode

PointT supports several named holiday periods and separate holiday behavior
for heating, hot water, and ventilation. The integration probes only the three known optional resources:

| PointT path | Access | HA mapping / note |
|---|---:|---|
| `/holidayMode/list` | R | Source and read-back for the Holiday periods calendar |
| `/holidayMode/configuration` | R | Additional/fallback period configuration source |
| `/holidayMode/activeModes` | R | Source for the Holiday mode active binary sensor |
| `/holidayMode/activated`, `/holidayMode/enabled` | R | Optional fallbacks for the active state |
| `/holidayMode` | W (POST) | Create one complete period; never retried automatically |
| `/holidayMode/{id}` | W (PUT/DELETE) | Update or delete one numeric period; never retried automatically |

HTTP 403 and 404 responses mean the capability is unavailable and prevent
recurring polling of that path. Returned payloads are parsed defensively:
multiple periods and common nested container shapes are supported, while
invalid entries are counted and skipped individually. Names and dates are
never included in diagnostics.

Holiday mode is independent of `/system/awayMode/enabled`. Calendar writes are
enabled only when PointT returns a current list plus a completely
recognized configuration. Updates preserve every non-calendar field from the
current list item. Each POST, PUT, or DELETE is followed by a bounded read-back
of `/holidayMode/list`; a timeout does not cause the mutation to be repeated.

## Heating circuits

| PointT path | User-facing name | Access | HA mapping / note |
|---|---|---:|---|
| `/heatingCircuits` | Available heating circuits | R | Internal: dynamic discovery |
| `/heatingCircuits/{hc}` | Heating circuit | R | Internal: circuit resources |
| `.../activeSwitchProgram` | Active schedule | R/W | Sensor (raw value); a select with every allowed value (A/B first, then further values such as `HP_OPTIMIZED`, "No time program") when at least two are allowed, the current one among them, and every allowed program A/B is readable; a value other than A/B is expected, untested |
| `.../controlType` | Control type | R/W | Diagnostic; safety-relevant configuration, read-only initially |
| `.../currentRoomSetpoint` | Desired temperature | R | Temperature sensor |
| `.../currentSuWiMode` | Current heating/cooling status | R | `off`, `forced`, `cooling`; on iCom gateways also `idle` (summer mode) |
| `.../suWiSwitchMode` | Heating/cooling switching | R/W | Read-only sensor initially: `off`, `automatic`, `forced`, `cooling` |
| `.../heatCoolMode` | Heating/cooling support | R | `heat`, `cool`, `heatCool` |
| `.../heatingType` | Circuit heating system | R | Diagnostic, for example underfloor heating or radiators |
| `.../manualRoomSetpoint` | Manual setpoint | R/W | Number in °C |
| `.../maxFlowTemp` | Maximum supply temperature | R/W | Number control in °C, disabled by default; uses the gateway's live limits within a broad 0–100 °C plausibility envelope |
| `.../name` | Heating-circuit name | R/W | Decoded sensor only when configured; on K30/K40 a text control (disabled) where reported writable with a known `valueConfig` coding (expected, untested) |
| `.../operationMode` | Operation mode | R/W | Select: Off, Manual, Auto |
| `.../overallStatus` | Operating status | R | Status sensor |
| `.../switchProgramMode` | Schedule type | R/W | Diagnostic sensor; supports the `level`, `levels`, and `absolute` modes; changed only in the schedule dialog after an explicit confirmation, because it changes the meaning of every switch point (expected, untested) |
| `.../switchPrograms` | Available schedules | R | Internal: dynamic discovery |
| `.../switchPrograms/{program}` | Schedule | R/W | Diagnostic enum sensor; changed as a whole week under Configure > Heating and hot water schedules (raw JSON array, one PUT, read-back) |
| `.../switchPrograms/name{program}` | Schedule name | R/W | Readable decoded configuration value |
| `.../temperatureLevels` | Available temperature levels | R | Internal: dynamic discovery |
| `.../temperatureLevels/comfort2` | Heating | R/W | Number in °C, when available |
| `.../temperatureLevels/eco` | Setback | R/W | Number in °C, when available |

When one circuit exposes both `.../roomtemperature` in °C and
`.../actualHumidity` in percent, Home Assistant also receives **Dew point
(calculated)**. It uses the Magnus formula with `a = 17.62` and `b = 243.12
°C`; the two inputs and constants are included as entity attributes. This is
not a PointT resource, the controller's own dew-point value, or its cooling
flow setpoint.

Observed `overallStatus` values:

| Raw value | Display |
|---|---|
| `ch_enabled` | Heating enabled |
| `ch_disabled` | Heating disabled |
| `emergency_mode` | Emergency mode |
| `floor_drying` | Screed drying |
| `summer_idle` | Summer idle |
| `boost` | Boost |
| `away` | Away |
| `holiday` | Holiday |
| `cooling_manual_on` | Manual cooling on |
| `cooling_manual_off` | Manual cooling off |
| `heating_manual_on` | Manual heating on |
| `heating_manual_off` | Manual heating off |
| `heating_auto` | Automatic heating |

The `overallStatus` values for hot-water circuits are
`dhw_enabled`, `dhw_disabled`, `auto`, `manual_off`, `manual_on_low`,
`manual_on_eco`, `manual_on_high`, `extra`, `away`, `holiday`,
`floor_drying`, and `td`.

## Domestic-hot-water circuits

| PointT path | User-facing name | Access | HA mapping / note |
|---|---|---:|---|
| `/dhwCircuits` | Available hot-water circuits | R | Internal: dynamic discovery |
| `/dhwCircuits/{dhw}` | Hot-water circuit | R | Internal: circuit resources |
| `.../actualTemp` | Actual hot-water temperature | R | Temperature sensor |
| `.../charge` | Extra hot water | R/W | Switch/action with start and stop |
| `.../chargeDuration` | Extra hot-water duration | R/W | Number in minutes |
| `.../chargeRemainingTime` | Extra hot-water remaining time | R | Duration sensor in minutes |
| `.../currentSetpoint` | Current hot-water setpoint | R | Temperature sensor |
| `.../currentTemperatureLevel` | Current temperature level | R | Status sensor |
| `.../activeSwitchProgram` | Active hot-water schedule | R/W | Where reported (iCom: read once per circuit during the search, 404 = none): sensor and a select of A/B (disabled by default; expected, untested) |
| `.../name` | Hot-water circuit name | R/W | Readable device name; on K30/K40 a text control (disabled) where reported writable with a known `valueConfig` coding (expected, untested) |
| `.../operationMode` | Hot-water operation mode | R/W | Select using app names: Off, Eco, Comfort, Auto, Eco+ |
| `.../overallStatus` | Hot-water status | R | Status sensor |
| `.../reduceTempOnAlarm` | Reduce temperature on alarm | R/W | Switch, after physical write test |
| `.../singleChargeSetpoint` | Extra hot-water setpoint | R/W | Number in °C |
| `.../tdMode` | Thermal disinfection | R | Status sensor |
| `.../temperatureLevels` | Available temperature levels | R | Internal: dynamic discovery |
| `.../temperatureLevels/eco` | Eco+ start temperature | R/W | Number in °C |
| `.../temperatureLevels/high` | Comfort start temperature | R/W | Number in °C |
| `.../temperatureLevels/low` | Eco start temperature | R/W | Number in °C |
| `.../temperatureLevels/off` | Off | R | Configuration value in °C |
| `.../highStop`, `.../lowStop`, `.../ecoStop` | Stop temperatures | 403 | Referenced by K40 but not exposed by PointT |
| `.../highChargingDelta`, `.../lowChargingDelta`, `.../ecoChargingDelta` | Charging delta TC1–TW1 | 403 | Expert parameter in K; not exposed by PointT |

PointT codes and app display names for operation mode:

| PointT code | App display |
|---|---|
| `Off` / `off` | Off |
| `low` | Eco |
| `high` | Comfort |
| `ownprogram` | Auto |
| `eco` | Eco+ |
| `HCprogram` | Follow heating program |

## Heat sources and central measurements

| PointT path | User-facing name | Access | HA mapping / note |
|---|---|---:|---|
| `/heatSources` | Available heat sources | R | Internal: dynamic discovery |
| `/heatSources/actualHeatDemand` | Current heat demand | R | Heating, hot water and/or frost range (`frost`, meaning not documented) |
| `/heatSources/actualModulation` | Current modulation | R | Measurement in % |
| `/heatSources/actualSupplyTemperature` | System supply temperature | R | Temperature sensor; the supply of the heating system (behind a buffer cylinder the heating side's flow), not necessarily the heat pump's own flow (TC1) |
| `/heatSources/chStatus` | Central heating status | R | Optional status; probed when omitted from the reference tree |
| `/heatSources/compressor/status` | Compressor status | R | Operating mode including heating, cooling, hot water, defrost, and alarm |
| `/heatSources/Source/eHeater/status` | Auxiliary-heater status | R | Operating mode including heating, hot water, defrost, and blocked states |
| `/heatSources/additionalHeater/operationMode` | Auxiliary-heater operation mode | R/W | Select: Off, On, Auto; only for the exact live capability |
| `/heatSources/hybrid/controlStrategy` | Hybrid control strategy | R/W | Select over the reported values the integration knows (at least two); without a list the two basic strategies (0.9.3-beta.7); created disabled, expected but untested on a real installation |
| `/system/energyTariff/electricity`, `gas`, `oil`, `pv` | Electricity, gas, oil price and feed-in tariff | R/W | Numbers within the reported limits and step, in the reported unit; gas and oil on a K30/K40 each when reported, on a room controller after the heat source type, else both (0.9.3-beta.7); created disabled, expected but untested on a real installation |
| `/heatSources/hybrid/lowNoise/shortcut` | Hybrid low-noise mode (room controller) | R/W | Since 0.9.3-beta.7, probed only on a room controller of a hybrid; a sensor, and where writable a mode select and a duration number (both disabled); written as a whole, expected but untested on a real installation |
| `/heatSources/additionalHeater/primary/status` | Primary auxiliary-heater status | R | Optional operating state; K30/K40 gateways answer 403 or 404, which gives no entity |
| `/heatSources/serviceReminder` | Service reminder | – | Listed by some K40 gateways and refused (403); no entity, no repair notice |
| `/heatSources/additionalHeater/primary/type` | Primary auxiliary-heater type | R | Static diagnostic, disabled by default |
| `/heatSources/currentEmergencyMode` | Emergency mode | R | Optional operating state |
| `/heatSources/emStatus` | Energy management status | R | Diagnostic status |
| `/heatSources/flameStatus` | Flame status | R | Status; relevant only to suitable hybrid systems |
| `/heatSources/type` | Overall heat-source type | R | Diagnostic; used by systems that expose no indexed heat-source type |
| `/heatSources/{hs}` | Heat source | R | Internal: dynamic discovery |
| `/heatSources/{hs}/actualPower` | Current power | R | Instantaneous power in W or kW |
| `/heatSources/{hs}/brineCircuit/collectorInflowTemp` | Brine inlet temperature | R | Brine coming back from the ground collector into the heat pump; the warmer one while it heats |
| `/heatSources/{hs}/brineCircuit/collectorOutflowTemp` | Brine outlet temperature | R | Brine leaving the heat pump for the ground collector |
| `/heatSources/{hs}/defrostActive` | Defrost active | R | Boolean or status value, depending on the gateway |
| `/heatSources/{hs}/heatPumpType` | Heat-pump type | R | Diagnostic: air/water, brine/water, or exhaust-air/water |
| `/heatSources/{hs}/numberOfStarts` | Starts by operation | R | Independent `emonValue` cumulative counters: `total`, `ch`, `cooling`, `dhw`, `pool`; validated whole numbers |
| `/heatSources/{hs}/powerPercentage` | Current power percentage | R | Instantaneous measurement in % |
| `/heatSources/{hs}/supplyFlowCondenserTemp` | Condenser outlet temperature (TC3) | R | Diagnostic temperature |
| `/heatSources/{hs}/type` | Heat-source type | R | Diagnostic |
| `/heatSources/{hs}/workingTime` | Operating time by operation | R | Multipart cumulative counter |
| `/heatSources/info` | Heat-source information | R | Internal/diagnostic structured object |
| `/heatSources/numberOfStarts` | Number of starts | R | Independent `floatValue` cumulative diagnostic counter, enabled by default; 15-minute or 30-minute polling according to the selected profile |
| `/heatSources/passiveCooling/inflowTemp` | Cooling frost protection temperature | R | Optional temperature; as in the app a minimum temperature against frost (measured value or setpoint not confirmed) |
| `/heatSources/pvContactState` | PV contact status | R | Optional operating state |
| `/heatSources/returnTemperature` | Return to the heat source | R | Temperature sensor |
| `/heatSources/smartFunction/active` | Smart Function active | R | Optional operating state |
| `/heatSources/smartFunction/enabled` | Smart Function enabled | R | Read-only diagnostic initially |
| `/heatSources/standbyMode` | Standby mode | R | Optional operating state |
| `/heatSources/systemPressure` | System pressure | R | Pressure sensor in bar; validated range values as attributes and optional derived status sensor |
| `/heatSources/systemPressureRange` | Permitted pressure range | R | Six static diagnostic sensors in bar |

A supported multipart `numberOfStarts` resource keeps stable entities for the
known keys even with a partial payload; missing values remain unknown.
The general counter and source-specific totals are not assumed to be equal.
No total is calculated from partial counts, and a failed read never switches
an entity to another source. See [start counters](start-counters.md) for numeric
validation, recovery and migration behavior. This does not add a predefined
`pool` key to `workingTime`.

PointT returns the pressure range as a structured `values` object. The
integration creates one entity for each of `highSystemPressure`,
`absoluteHighPressure`, `lowSystemPressure`,
`shutOfPressureThreshold`, `highPressureThreshold`, and
`lowPressureThreshold`.

Heat-source type aliases are normalized only at the Home Assistant presentation
boundary. In particular, `gas_boiler` is displayed as **Boiler** without using
the type of one heat source to infer that the complete installation is or is
not a hybrid system.

The optional paths listed above may be omitted from a gateway's reference
tree. Discovery probes this bounded
catalog once. Per-source paths are generated only for heat-source IDs returned
by PointT; the integration never assumes that `hs1` or `hs2` exists. A path is
polled only after a successful response with the expected type and unit.
Unsupported paths and schema mismatches create no entity.

## Energy counters

All EMON values are cumulative energy counters in kWh, not current electrical
or thermal power.

| PointT path | Area | Access |
|---|---|---:|
| `/heatSources/emon/totalConsumption` | Total | R |
| `/heatSources/emon/chConsumption` | Heating | R |
| `/heatSources/emon/dhwConsumption` | Hot water | R |
| `/heatSources/emon/coolingConsumption` | Cooling | R |

Each available EMON response can contain these subvalues:

| Raw key | User-facing name | Rule |
|---|---|---|
| `compressor` | Heat-pump electricity consumption | Do not call it “compressor energy”; it may include assigned standby consumption |
| `eheater` | Electric auxiliary-heater consumption | Missing does not mean zero (exception: a heat source's own collection, see below) |
| `electricity` | Electricity consumption | Prefer the direct value when available |
| `outputProduced` | Heat or cooling energy produced | Display as “Cooling energy produced” in the cooling area |

Derived total values:

- **Total electricity consumption:** direct `electricity`, or
  `compressor + eheater` only when both components are complete. A heat
  source's own collection (`/heatSources/hsN/emon/...`) that reports no
  `eheater` part at all counts `compressor` alone (a hybrid system's heat
  pump has no electric heater, #138).
- **Environmental energy:**
  `outputProduced - compressor - eheater`, only for complete, finite,
  non-negative inputs and a non-negative result, for the total, heating, hot
  water and pool collections alike. The entities are named, for example,
  **Total – Environmental energy (calculated)** so they cannot be confused with
  a value supplied directly by PointT. A negative result (the parts are read at
  different times, and standby consumption is allocated per area) is not shown
  and never starts a new meter cycle. The entities of heating, hot water and
  pool are created disabled; cooling has none, as its collection has no
  auxiliary heater.
- A cooling response with HTTP 200 and only zero-valued counters does not prove
  that cooling equipment exists.

## System values

| PointT path | User-facing name | Access | HA mapping / note |
|---|---|---:|---|
| `/system` | System resources | R | Internal: discovery |
| `/system/awayMode` | Away functions | R | Internal: discovery |
| `/system/awayMode/enabled` | Away mode | R/W | Switch, after physical write test |
| `/system/brand` | System brand | R | Diagnostic |
| `/system/bus` | System bus | R | Diagnostic |
| `/system/country` | System country | R | Diagnostic entity, disabled by default |
| `/system/dateTime` | System time | R/W, or R (K30/K40 with firmware 16.00.01) | Diagnostic entity, disabled by default; never a control, never written |
| `/system/seasonOptimizer/mode` | Season switching | R/W when advertised | Select with individually advertised options; known codes: `off`, `automatic`, `forcedHeat`, `forcedCool` |
| `/system/globalSeasonOptimizer/currentMode` | Current heating/cooling status | R | Actual status: `off`, `heating`, `cooling`; legacy mode codes remain recognized; disabled by default |
| `/system/iSRC/supportStatus` | iSRC support | R | Static diagnostic status, disabled by default |
| `/system/info` | System information | R | Static text diagnostic sensor with module names and versions; sanitized details as attributes, internal token fields discarded there. The plant model reads the type number (`Id`) and place (`Tok`) of each row: attribute `components` of the heat generator sensor, diagnostics block `plant` |
| `/system/silentMode/enabled` | Silent mode | R/W | Select: Off, Automatic, On; only for the exact live capability |
| `/system/sensors` | System sensors | R | Internal: discovery |
| `/system/sensors/temperatures` | Temperature sensors | R | Internal: discovery |
| `/system/sensors/temperatures/outdoor_t1` | Outdoor temperature | R | Temperature sensor |
| `/system/sensors/temperatures/outdoorTemperatureSource` | Outdoor temperature source | R | Diagnostic |
| `/system/type` | System type | R | Diagnostic |
| `/system/variableTariff` | Variable electricity tariff | R | Internal: discovery |
| `/system/variableTariff/supportStatus` | Variable-tariff support | R | Diagnostic |
| `/system/variableTariff/ch/midPriceSetpoint`, `ch/lowPriceDelta`, `ch/highPriceDelta` | Variable-tariff heating setpoints | R/W | Since 0.9.3-beta.7 three numbers (mid-price setpoint and the absolute low-price and high-price setpoints) only while all three are writable with limits; the readings stay; created disabled, expected but untested on a real installation |
| `/system/variableTariff/ch/optimization`, `dhw/optimization`, `dhw/highPriceEnable`, `dhw/lowPriceEnable`, `tariffId` | Variable-tariff switches and tariff | R/W | Since 0.9.3-beta.7 switches with exactly the two advertised values; the tariff a selection only with a list; created disabled, expected but untested on a real installation |

## Optional path catalog

The integration combines a bounded set of known optional PointT paths with
dynamic references returned by the gateway. Concrete circuit, heat-source, solar,
ventilation-zone, room-zone, and room-device IDs are derived from discovered
containers; they are never generated as an assumed numeric sequence.

| Family | Read-only paths included in discovery |
|---|---|
| Heating circuit | humidity, supply and room temperatures, boost state/duration/remaining time/temperature, cooling control/mode/thresholds/setpoints, open-window state, operation setpoints, pump modulation, setpoint optimization, summer/winter thresholds, temporary setpoint |
| Hot water and FriWa | FriWa supply temperature and pump modulation, inlet/outlet temperatures, learning week, manual and operation setpoints, showers available, recirculation state, safety temperature, service sensor values, volume flow, water consumption |
| Heat source and hybrid | electricity/gas totals, per-source operating hours and energy, pool state/temperatures, active hybrid source, bivalence point, strategy, outdoor state/variant, and reminder state |
| System | appliance state/model/firmware, health, iSRC installation state, power guard/limitation, low-noise and silent mode, season optimizer thresholds/mode, additional system temperatures, units, energy tariff, and variable-tariff state |
| Solar | collector and tank temperatures, maximum temperature, limit state, pump modulation, and yield |
| Pool | current and target temperature, enabled state, and auxiliary-heater mode |
| Ventilation | manual fan target and per-zone fan level, filter lifetime, air-quality/humidity limits, mode, supply temperature, and ventilation level; disabled diagnostic readings of the demand, exhaust, extract and outdoor air temperature, indoor air quality and humidity; writable: mode and filter run time |
| Zones and room devices | current and target climate values, child lock, heating/cooling modes, battery, signal, connection state, errors, assignment, and static product information |
| Photovoltaics | enabled and surplus-available states |

Only scalar or safely decomposable structured responses with a curated path
and plausible schema become entities. New optional fields start read-only until
an explicit write policy and physical confirmation exist. Successful
discovery determines polling; HTTP 403/404 and schema mismatches are retained
only as value-free diagnostics and do not consume the recurring request
budget.

Historical `/recordings/...` paths and a separate shared-energy tariff service
also exist. Historical series are not normal current-state
entities and therefore remain outside this catalog until an opt-in statistics
import can enforce time ranges, deduplication, and a strict request budget.
Of the separate tariff service only the optimised hours of an iCom heat pump
with the tariff optimisation on are read (since 0.9.3-beta.7, once a day, read only,
see [heating controls](heating-controls.md#variable-electricity-tariff));
prices, tariff names and offers are not read.

## Gateway values

Reviewed supplemental metadata is read after functional discovery. Device
`productName` and `numberOfRefrigerantCircuitsInstalled` retain their existing
sensor identities but leave periodic polling after a valid read-only response.
The reviewed administrative leaves `/gateway/tosAccepted`, `/system/dateTime`,
`/gateway/wifi/mac`, and device `inclusionTime`/`sgtin` also use this bounded
startup phase. The first three, the Wi-Fi signal strength and the IP addresses
are diagnostic entities disabled by default; the device values gain no
entity. Their personal values are not exported and not stored. Temporary failures recover automatically; see the
[startup recovery rules](architecture.md#nonessential-startup-reads).

| PointT path | User-facing name | Access | HA mapping / note |
|---|---|---:|---|
| `/gateway` | Gateway resources | R | Internal: discovery |
| `/gateway/brand` | Gateway brand | R | Device information |
| `/gateway/dateTime` | Gateway time | R | Diagnostic |
| `/gateway/internetTimeStatus` | Internet time status | – | Listed by K30/K40 with firmware 16.00.01 and refused (403) by the cloud; no cloud entity, no repair notice. Read by the local access: disabled diagnostic entity |
| `/gateway/dataProcessing/progress` | Data processing progress | R | Diagnostic value in percent, disabled by default |
| `/gateway/dataProcessing/status` | Data processing status | R | Static diagnostic status, disabled by default |
| `/gateway/serialId` | Serial number | R | Device information and diagnostic entity disabled by default |
| `/gateway/swPrefix` | Software family | R | Diagnostic |
| `/gateway/thirdPartyLicenseInformation` | License information | R | Omitted entirely; advertised presence remains in diagnostics |
| `/gateway/tosAccepted` | Acceptance of terms of service | R/W | Diagnostic entity, disabled by default; never a control, never written |
| `/gateway/tzInfo` | Time-zone information | R | Internal: discovery |
| `/gateway/tzInfo/timeZone` | Time zone | R/W | Diagnostic; where reported writable also a selection, disabled by default, written once as a text and read back (cloud only) |
| `/gateway/update` | Update information | R | Internal: discovery |
| `/gateway/update/triggerRequest` | Start an offered update | W | Button **Start gateway update**, disabled by default, available only while the firmware update list offers an update; one request per press, never repeated |
| `/gateway/update/enabled` | Automatic updates | R/W | Diagnostic, disabled by default; never written (the automatic updates are switched through the firmware update service) |
| `/gateway/leds/inactivityTimeout` | LED switch-off time | R/W | Diagnostic, disabled by default; where reported writable also a number within the reported limits and step, disabled by default |
| `/gateway/wizardStepsDone` | Completed setup steps | R/W | Diagnostic text, disabled by default; never written |
| `/gateway/test` | Test resource | – | Never read |
| `/gateway/update/status` | Gateway update status | R | Diagnostic |
| `/gateway/uuid` | Gateway UUID | R | Diagnostic entity, disabled by default |
| `/gateway/versionFirmware` | Firmware version | R | Device information and diagnostic entity |
| `/gateway/versionHardware` | Hardware version | R | Device information and diagnostic entity |
| `/gateway/wifi` | Wi-Fi information | R | Do not expose |
| `/gateway/wifi/versionFirmware` | Wi-Fi firmware version | R | Since 0.9.3-beta.7 a diagnostic entity, disabled by default; read on room controllers also when not listed |
| `/gateway/wifi/versionFirmwareBuild` | Wi-Fi firmware build | R | Since 0.9.3-beta.7 a diagnostic entity, disabled by default; read on room controllers also when not listed |
| `/gateway/hmip/versionOS` | HmIP operating system version | R | Since 0.9.3-beta.7 a diagnostic entity, disabled by default; read on room controllers also when not listed |
| `/gateway/hmip/versionApplication` | HmIP application version | R | Since 0.9.3-beta.7 a diagnostic entity, disabled by default |
| `/gateway/wifi/ip` | IP information | R | Do not expose |
| `/gateway/wifi/rssi` | Wi-Fi signal strength | R | Diagnostic entity, disabled by default; signal strength in dB or dBm as reported |
| `/gateway/wifi/ip/ipv4` | IPv4 address | R | Diagnostic entity, disabled by default |
| `/gateway/wifi/ip/ipv6` | IPv6 address | R | Diagnostic entity, disabled by default |
| `/gateway/wifi/mac` | MAC address | R | Diagnostic entity, disabled by default |
| `/gateway/wifi/ssid` | Wi-Fi networks/SSID | R | Do not expose |

Below `/gateway/wifi` only the two version paths, the signal strength, the
IPv4 and IPv6 addresses and the MAC address are shown, each as a diagnostic
entity disabled by default; the addresses are not exported in the
diagnostics and not stored. The network name, access point lists, the pairing
state and every other value of that branch stay private (no entity, no
diagnostics value, no stored value).

## Write release policy

The 24 resources reported as writable by a real installation are not exposed
automatically as controls. The first safe release tier includes:

- operation mode for every dynamically discovered heating circuit;
- manual room setpoint and available temperature levels;
- hot-water operation mode and available temperature levels;
- extra hot water with duration and setpoint;
- away mode;
- silent mode with the three gateway-advertised values Off, Automatic, and On;
- auxiliary-heater mode with the values Off, On, and Auto;
- maximum supply temperature with whole-degree steps and gateway-specific
  limits, disabled by default as an installer-level control.

Schedules, control type, names, and all gateway, time, and administrative
values remain read-only or internal initially. They
need additional device profiles, verified limits, and physical write/read-back
tests.

This release tier is implemented as dynamic selects, number controls, and
switches. A control is created only for an exact path and data-type match.
Each enum uses its own advertised options, including subsets and new codes.
Number controls adopt finite, ordered gateway limits. UI increments do not
introduce undocumented write restrictions. A transaction sends
one PUT without automatic retry and confirms the state using up to three
staggered single-resource requests. The **Manual → Auto → Manual** sequence for
heating-circuit operation mode succeeded on the K40. Silent Mode also completed
an **Off → Automatic → Off** physical write/read-back round trip. Auxiliary
heater mode completed an **Off → Auto → Off** round trip without activating the
heater. Maximum supply temperature completed a **40 → 41 → 40 °C** round trip
using the live 30–60 °C limits reported by the K40. Physical individual tests
for the remaining controls are still pending.
