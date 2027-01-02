# API, firmware and specification compatibility

This page records which systems are supported, which specification the local
access is built on, which
real systems and firmware versions were checked, and how the integration
reacts when the cloud or a gateway reports something different from what it
knows. It is maintained together with
[resource contracts](resource-contracts.md) and the
[specification status](specification-status.md).

<!-- site:user -->

## Home Assistant

The integration requires Home Assistant 2026.5.0 or newer: from that release a
setup dialog can continue directly with the local access of the new entry. The
automated checks run the full suite on Home Assistant 2026.5.4, 2026.9.2 and
the current release.

Home Assistant allows one connection class (`iot_class`) per integration.
This one is registered as *cloud polling*, although a K40/MX400 and an iCom
gateway also work with a local access only, without the cloud.

## Supported systems at a glance

**What works on which gateway:**

| Gateway or device | Cloud | Local readings | Local changes | Without a cloud account |
|---|:---:|:---:|:---:|:---:|
| [**K40/K40RF**](systems/mx400-k40.md) – MX400 internet module, K40 RF Connect-Key | ✅ | ✅ | via the cloud | ✅ readings |
| [**iCom**](systems/km200-icom.md) – KM200, KM100, KM50, IP inside, MB LAN 2/LANi, IVT/Bosch IP module | ✅ | ✅ | ✅ | ✅ |
| [**K30/K30RF**](systems/mx300-k30.md) – MX300 internet module, K30 RF Connect-Key | ✅ | – | – | – |
| [**K21/K21RF**](systems/mx300-k30.md#what-about-the-mx210-and-mx220-k21k21rf) – MX210/MX220 internet module, K21 Connect-Key | ✅ | – | – | – |
| [**Room controllers**](systems/room-controllers.md) – TC100.2, EasyControl CT200 | ✅ | – | – | – |
| [**Wallboxes**](pointt-wallboxes.md) – Power Charge 7000i S | ✅ | – | – | – |
| [**Air conditioners and air care**](systems/more-devices.md) – air conditioners, dehumidifiers, air purifiers | ✅ | – | – | – |
| [**Water**](systems/more-devices.md) – water heaters, WE800i and other water softeners | ✅ | – | – | – |

<sub>Local access on K40/K40RF needs gateway firmware 15.00.01 or newer.</sub>

**Accesses per gateway:** the cloud access is the app account (SingleKey ID)
or the Open Web API (a key of your own); each system uses one of them, alone
or together with the local access.

| Gateway or device | App account | Open Web API | Local access |
|---|:---:|:---:|:---:|
| K40/K40RF (MX400) | ✅ | ✅ | ✅ |
| K30/K30RF (MX300) | ✅ | ✅ | – |
| K21/K21RF (MX210/MX220) | ✅ | – | – |
| iCom (KM200, IP module and the others above) | ✅ | – | ✅ |
| Room controllers, wallboxes, air conditioners, air care and water | ✅ | – | – |

The same table decides which accesses the setup dialog offers. Which one suits
your system: [Which access suits me?](access-guide.md); limits of the Open Web
API: [Open Web API](open-web-api.md#which-systems).

The integration uses the cloud shared by the heating apps of Bosch,
Buderus and the other brands of the group. Compatibility depends on the
resources exposed for the specific account, gateway, controller and heating
system.

| Status | Systems |
|---|---|
| In use | Many installations with heat pumps and gas condensing boilers; see [confirmed installations](confirmed-installations.md) |
| Brands | Bosch, Buderus, IVT, Junkers, Nefit, Worcester, Vulcano and e.l.m. leblanc use the same gateways and the same cloud. Sign in with the account of MyBuderus (Buderus; select **Buderus** during setup), HomeCom Easy (Bosch, Junkers, Nefit, Worcester, Vulcano, e.l.m. leblanc) or IVT Anywhere II (IVT); for both select **Bosch**. In use with Bosch and Buderus systems and with a Junkers Supraeco T (cloud and local access). Local access: K40/K40RF gateways of Bosch, Buderus, IVT, Vulcano and Worcester, in use with Bosch and Buderus; iCom gateways, in use with Buderus and Junkers |
| Designed for | Systems with an MX300 or MX400 internet module or a K30 RF/K40 RF Connect-Key, reported by PointT as K30/K30RF or K40/K40RF gateways |
| K21/K21RF gateways (MX210/MX220) | Recognised by their reported device type and shown as their own gateway class in diagnostics; they use the general heating discovery through the cloud |
| Optional when reported | Solar, pool, ventilation, room zones, room devices, PV status (read only; the PV inverter is coupled in the app), hybrid and tariff resources |
| Room controllers (RRC 2.0) | TC100.2: zone readings and control, programs, temporary setpoint, open window detection, one-day absence, hot water mode, boost, away mode and next switch point confirmed; editing switch points, other absences and hot water settings, heating circuit, fault and maintenance sensors, energy history and radio device settings untested. Cloud only, no local access. See [room controllers](room-controllers.md) |
| Electric instantaneous water heaters | Reported with the model code `ewi-dna-hpp`: inlet and outlet temperature, water flow, the temperature table of the uses (hand wash, shower, bath, dish wash), the safety temperature, water and electricity consumption, power, power percentage, starts and operating hours become entities through the general discovery. Read only, unless the gateway reports the device type WDDW2: then the controls of WDDW2 water heaters apply where the device reports a value as writable (see [WDDW2 types](wddw2-types.md)). Expected, untested on a real installation |
| Additional device families | Midea/RWH water heaters, Midea Climate Series, seven air purifier families, Dry 4000i/6000i/8000i and wallboxes (controls expected, untested); see [device families](device-support-plan.md) |
| Optional local access | K40/K40RF gateways with firmware 15.00.01 or newer, read-only over the local network next to the cloud access; only the heating system, not air conditioners, wallboxes or other devices of the account. See [checked systems](#checked-systems) |
| Local access for iCom gateways | KM200, KM100, KM50, IP inside, MB LAN 2/LANi and the IVT/Bosch IP module: readings and changes next to the cloud or without a cloud account; a change takes the way of the readings, and the other way takes over when the first cannot. See [iCom local access](icom-local-access.md) |
| Not covered | Matter devices, arbitrary MQTT devices and gateway network administration |

The additional device families use their own adapters and supported Home
Assistant entity types. Available functions depend on identification,
reported metadata and explicit device selection.

An unlisted model may still work because discovery is capability based. A
listed gateway does not by itself guarantee that every entity or control is
available. Missing capabilities are simply omitted without affecting the rest
of the integration.

The brands of the group use the same gateways and the same cloud, so their
systems work like those of Bosch and Buderus. What decides during setup is the
app the system is registered in, not the logo on the appliance:

- MyBuderus (Buderus): select **Buderus** and sign in with the SingleKey
  ID of that app.
- HomeCom Easy (Bosch, Junkers, Nefit, Worcester, Vulcano, e.l.m. leblanc)
  and IVT Anywhere II (IVT): select **Bosch** and sign in with
  the SingleKey ID of that app.

The local access recognises K40/K40RF gateways of Bosch, Buderus, IVT,
Vulcano and Worcester; the local access for iCom gateways is described in
[iCom local access](icom-local-access.md). The
[confirmed installations](confirmed-installations.md) list the systems
reported so far, among them Bosch and Buderus heat pumps and boilers and a
Junkers Supraeco T with an iCom gateway, over the cloud and the local access.
If you use a system of another brand, please share it in
[Share your installation](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/discussions/81).

Home Assistant shows a uniquely identified MX300/MX400 internet module as the
system model. K30/K40 is the gateway type that PointT reports for these modules
and remains visible in diagnostics and the gateway hardware data.

> [!IMPORTANT]
> The PointT Cloud API is not a publicly guaranteed API. Cloud-side changes may
> affect the integration. Keep the original Bosch or Buderus app available for
> commissioning and service work.

## Done in the app, and deliberate differences

Some functions stay in the Bosch or Buderus app, and in a few places the
integration deliberately works differently from the app. Each point links to
its details.

**Stays in the app:**

- **Pairing, passwords and terms of use:** adding a gateway to the account,
  setting its passwords and accepting the terms of use
  ([setup](setup.md#requirements)). The part number the cloud keeps for the
  gateway is shown as a disabled diagnostic sensor
  ([gateway and system](entities.md#gateway-and-system)).
- **Pairing radio room devices of a K30/K40 zone controller:** it needs the
  device key. Creating and deleting zones, their names and symbols, the zone
  of a radio device and removing a radio device are possible in Home Assistant
  ([zone controls](zone-controls.md#names-symbols-and-radio-devices-of-the-zones)).
- **Private password of an iCom gateway:** setting or changing it
  ([iCom local access](icom-local-access.md#not-included)).
- **Installing a firmware update by itself:** Home Assistant shows an offered
  update and never installs it on its own; a disabled button can start an
  offered update when you press it
  ([firmware update](entities.md#firmware-update)).
- **Choosing a tariff:** on iCom gateways in the EasyRemote or IVT
  Anywhere app; on a K30/K40 setting up the variable tariff again after
  signing it off, in the HomeCom Easy app
  ([variable electricity tariff](heating-controls.md#variable-electricity-tariff)).
- **Heating system type of a room controller:** changing it resets the
  heating curve settings, so it is changed only in a dialog with a
  confirmation, never by an entity
  ([heating circuit](room-controllers.md#heating-circuit)).
- **Rooms and radio devices of a room controller:** creating and deleting
  rooms (the room name can be changed), pairing and removing radio devices
  ([discovery and readings](rrc-zones-and-schedules.md#discovery-and-readings),
  [radio devices](rrc-zones-and-schedules.md#radio-devices)).
- **PV inverter:** the connection between the gateway and a PV inverter (its
  address and port) is set up in the HomeCom Easy or MyBuderus app; the
  integration only reads the PV status values.
- **Starting the EcoDesign export of a room controller**; its status and
  coefficient are shown
  ([energy history](room-controllers.md#energy-history)).
- **Currency of a wallbox's electricity price**
  ([wallbox controls](pointt-wallboxes.md#controls-and-additional-readings)).
- **Opening the pairing window for radio devices**
  (`/devices/inclusionTime`): an open window lets new radio devices into the
  system, so the integration never opens it
  ([sensitive diagnostic values](entities.md#sensitive-diagnostic-values)).
- **Sharing additional cloud devices** with other accounts and accepting
  devices shared by others ([setup and separation](bacon-connection.md#setup-and-separation)).
- **Approvals of service companies:** granting, declining or revoking a
  company's access; Home Assistant shows whether installer access is on or
  off ([gateway and system](entities.md#gateway-and-system)).

**Deliberate differences from the app:**

- **Every notification is listed** with its display level, also one below
  the user's level, and a fault at another level still counts
  ([current and history entries](faults.md#current-and-history-entries)).
- **Hot water of a room controller:** each hot water entity follows the flags
  of its own value; the reported hot water system hides nothing
  ([hot water](room-controllers.md#hot-water)).
- **Program names on iCom gateways** are not offered for changing, as in the
  HomeCom Easy and MyBuderus apps; on K30/K40 gateways they are
  ([program names](heating-controls.md#program-names)).
- **Holiday periods without circuits:** the integration does not fill in
  modes or circuits the gateway did not report
  ([holiday periods](holiday-periods.md#limitations-and-troubleshooting)).
- **Current level of a time program:** worked out from Home Assistant's clock
  in the gateway's time zone, not from the gateway's own clock
  ([heating circuits](entities.md#heating-circuits)).
- **Days of the recordings:** which day is current follows Home Assistant's
  clock and time zone ([recordings](recordings.md#limits)).
- **No humidity comfort rating** on room controllers
  ([system, faults and maintenance](room-controllers.md#system-faults-and-maintenance)).
- **No hot water week derived from the heating week** on room controllers
  ([hot water week program](rrc-zones-and-schedules.md#hot-water-week-program)).
- **No fixed CO2 factor per heat source**
  ([starts per day and CO2](entities.md#starts-per-day-and-co2-with-home-assistants-own-tools)).
- **Starts and run times** are read every 15 minutes (30 in the
  cloud-friendly profile), all the time; the app refreshes them every minute,
  but only while its view is open
  ([normal polling](request-behavior.md#normal-polling-and-request-savings)).
- **Room and device lists** of the gateway are read hourly: new rooms or
  radio devices can show up to an hour later than in the app
  ([normal polling](request-behavior.md#normal-polling-and-request-savings)).
- **iCom gateways are read all the time**, live values every two minutes at
  the earliest; the app reads every 15 seconds, but only while its page is
  shown ([gentle access](icom-local-access.md#gentle-access)).
- **No lock during a holiday or extra hot water:** the controls stay usable;
  a change can take effect only after the holiday
  ([holiday periods](holiday-periods.md#limitations-and-troubleshooting)).
- **Holidays with an HMI800 HP Light** change the dates only, the most
  cautious form where the apps differ
  ([older holiday formats](legacy-holidays.md#rules-from-the-component-list-expected-untested)).
- **Silent mode in Germany, Austria, Switzerland and Luxembourg:** the app
  hides it there; the integration offers it wherever the gateway reports it
  ([silent mode](heating-controls.md#silent-mode-low-noise-operation-and-pool)).

<!-- site:end -->

## Specification

| Source | Version | Used for |
| --- | --- | --- |
| Official Open Local API specification, `openapi/k40-local.yaml` | commit `9b27821` of 2026-12-16, `info.version` `v16.00.01` (pinned with its SHA-256 in `local_api/_data.py`) | paths, response schemas and parameters of the local access |
| Open Web API specifications, `openapi/k40-web.yaml` and `openapi/k30-web.yaml` | commit `9b27821` of 2026-12-16, `info.version` `v16.00.01` (pinned with their SHA-256 in `open_web_api/_spec_k40_web.py` and `open_web_api/_spec_k30_web.py`) | paths, response schemas, parameters and request limits (`x-rate-limits`) of the Open Web API; the differences of the two: [K30 and K40](architecture.md#k30-and-k40-in-the-open-web-api) |
| Official guide for creating and revoking the local token | [Developer Portal, Open Local API, authentication](https://developer.bosch-homecomfortgroup.com/developer/k40/open-local-api/authentication/) | sign-in of the local access; checked by hand, see below |

The catalog is generated with `scripts/update_local_api_catalog.py`. A newer
specification is never loaded at runtime: the script refuses a source with a
different checksum until the new version has been reviewed and the pin is
changed deliberately.

v16 also lists the folders of the resource tree (`refEnum`); the catalog leaves
them out, because the integration reads leaves only and finds them with its own
candidates. v16 renamed the groups of the paths; the catalog keeps the reviewed
group names, so saved local schedules keep their keys. Where v16 states a
stricter contract than real gateways send, the reading stays as before:

| v16 | Handling |
| --- | --- |
| allowed values listed for the energy management status, the refrigerant circuit status and the radio device assignment (`activeDhw` where v15 listed `activeDHW`) | a value or allowed value outside the list is read and counted as undeclared; only a setting keeps the strict list |
| one state map for a controller signal (`SignalValue`) | the map and the list of v15 are both read |
| module serial number and update module ID as text | a whole number is read as before |
| folders without the `writeable` flag | read as not writeable |
| markers of the ventilation readings declared (`open`, `short`, `invalid` 255 and 65535) | shown as unknown; also without a declaration |
| `/heatSources/hs1/refrigerant/status` as a path of its own | same polling class and entity as before |

### Reviewing a new specification version

1. Compare it with the pin. This reads the candidate with the same rules as the
   catalog and changes nothing:

   ```bash
   python -m scripts.compare_local_api_spec path/to/k40-local.yaml
   ```

   It compares the read contract: the successful JSON response, parameters,
   the examples, the sign-in scheme and the server. Examples are compared per
   path, so renaming an example does not hide a changed unit or value. Error
   responses and descriptions are not compared. Each difference is sorted into
   one of three classes and names the affected read templates, marked `shown`
   (a paired entity) or `read` (polling plan):

   | Class | Examples | Meaning |
   | --- | --- | --- |
   | `compatible` | new path, new optional field, new example, new allowed parameter value, a response value no longer documented, a parameter that becomes optional | Known contracts stay valid. A new path needs a polling class in `local_polling/_data.py` before it can be read, and a reviewed entity contract before anything is shown. |
   | `adapt` | changed type, format, unit, limit, marker or allowed value (also when stated only in an example), a field no longer guaranteed, an optional field removed, a new required or a removed parameter, renamed path parameters, a deprecated path, a changed sign-in scheme or server, an example that newly contradicts its meaning, anything the extraction does not know (reported with its place) | Review the adapters and tests before moving the pin. |
   | `breaking` | a known path, schema or guaranteed field removed | Plan the removal; entities based on it lose their local value. |

   A renamed schema shows up as removed and added; a reordered `allOf` list as
   changed entries. Both err on the side of a review.

   Exit codes: `0` nothing or only compatible changes, `3` adaptation needed,
   `4` something breaks; a crash exits with `1`. `--json` gives the same
   report in machine-readable form.
2. Review the changes and adapt the narrow, hand-written adapters and their
   tests. Code is never generated from the specification. A new field or path
   never becomes an entity, a write command or a mandatory read on its own.
3. Check the sign-in guide against the checklist below.
4. Move the pin with `scripts/update_local_api_catalog.py` (new commit and
   checksum) and run the full test suite, including
   `tests/test_spec_examples.py`.

Nothing is reported to the manufacturer or published automatically; open
questions about a contract are first documented here.

### Sign-in checklist

The resource specification describes only the read operations (264 without the
folders). Token creation and revocation are described in the separate guide;
for a new version, check by hand:

- the address and method of the token request and of the revocation;
- the confirmation on the device (button or presence confirmation) and its
  time limit;
- the format and lifetime of the token and how a revoked token is answered;
- whether the token remains read-only.

For v16 the sign-in is unchanged. According to the guide, a revocation now
ends only the token it is sent with; the token dialog already reports the
refusal for another token as a refusal
([local enrollment](local-enrollment.md)), so nothing changes.

Any change here is a change of `local_auth.py`, `local_enrollment.py` and their
tests, never a silent update.

### Known deviations of the official examples

The examples are checked against their meaning, not only against the schema
(`tests/test_spec_examples.py`):

| Example | Deviation | Handling |
| --- | --- | --- |
| return temperatures (`/heatSources/returnTemperature`, `…/returnFlowTemp`) | `-3276.8`, a tenth of the declared marker `-32768` | treated as an error marker, never as a temperature |
| `/devices/{deviceId}/type` | value outside its own allowed values | text shown as reported |

### Known deviations of real firmware

These come from reports of real gateways, not from the official examples. The
read check accepts them only as named here; every other deviation from the
pinned schema is still rejected.

| Resource | Deviation | Handling |
| --- | --- | --- |
| `/system/basicInfo` | a module row without `ModuleSerialNumber`, `ModuleHwIdentStr` or `Ver` (reported for a burner module of a K40RF on firmware 15.00.01) | accepted; the missing value stays missing, nothing is filled in. A module without a serial number is left out of the identity comparison |
| `/system/basicInfo` | a `null` or another type in a module field, a whole number instead of a text, a row without `Tok` or `Id`, a timestamp of another form (for example in milliseconds), another `writeable` flag, the status in another letter case | accepted: `null`, a fraction or another type counts as a missing field, a whole number as its digits; a module serial number given as a number beyond 2^53 (it may be a rounded double, as `5.703731019068751e+21` in the vendor's own example) is left out of the identity comparison on both sides; a row without place or type is left out; the timestamp (not used) is read as empty. The gateway ID and the module list itself stay strict |
| any readable resource | a value its pinned schema does not list yet, a unit in a spelling the cloud reads (for example `KWh`, `degC`) | read; such a value is counted as `undeclared_values` (see [resources of the local access](local-api-resources.md)). The answer of a setting keeps its strict list |
| recordings | a faulty slot, a group whose end lies before its start | only that slot or group is left out (see [recordings](recordings.md)) |

<!-- site:user-2 -->

## Checked systems

| System | Gateway firmware | Access | Evidence |
| --- | --- | --- | --- |
| K40 heat pump gateway (`K40RF_v1`) | 15.00.01 | cloud and local | anonymized cloud capture `tests/fixtures/contracts/captures/k40-cloud-2026-11-05.json`, practical checks on a real installation |
| Room controller TC100.2 (RRC 2.0) | 05.04.00 | cloud only, no local access | zone readings, manual/schedule mode and manual setpoint confirmed by a user (issue 113); program selection, temporary setpoint with its clear button, advancing the next switch point, open window detection of a zone, a one-day absence, hot water mode, boost and away mode confirmed by the same user, and the radio devices with their battery and valve state look right (issue 122); the other room controller functions expected, untested, see [room controllers](room-controllers.md) |
| Room controller CT200 (RRC 2.0) | – | cloud only, no local access | synthetic fixture `tests/fixtures/contracts/rrc/ct200-shapes.json`; no installation report yet |

Room controllers of the RRC 2.0 platform have no local access: no local
interface is documented for them and their app connects only through the
cloud. [Room controllers](room-controllers.md) lists every function with
what is confirmed and what is expected, untested; the discovery details are
in [room controllers of the RRC 2.0 platform](rrc-zones-and-schedules.md#room-controllers-of-the-rrc-20-platform).

### Local access: checked on a real system and not verifiable there

Checked in practice on a real installation (K40 gateway, firmware 15.00.01):

- discovery on the network, adding the local access with an existing token,
  identity comparison with the cloud;
- regular reading of about 180 local resources, including the signal list, with
  the cloud running and with the cloud access switched off at runtime;
- local values for paired entities, local-only sensors, the local error list as
  a second fault source (with no active fault), and diagnostics without
  credentials or network data.

Not verifiable there, so covered only by tests:

- further heating circuits, solar, ventilation and room zones over the local
  access, radio devices and their zone relations, module or gateway exchange;
- signing in with the details printed on the device (it creates a new token on
  the gateway), a real certificate change, removing and adding the local access
  again;
- a start that needs a new cloud sign-in, real network and certificate
  failures, long-term stability, other brands and firmware versions;
- the same fault reported by both sources (no fault occurred so far).

The local access covers only the heating and ventilation system of the gateway.
Air conditioners, wallboxes and other devices of the same account have no local
access through it. Only the K40 gateway has a documented local interface, and
the integration uses it for reading only; iCom gateways have a local access
of their own (see [iCom local access](icom-local-access.md)). All other
device families are connected through the cloud. Depending on the model, the local energy readings
may not include the consumption parts (compressor, auxiliary heater,
electricity); these then come only from the cloud, and values calculated from
them show nothing without it.

Further systems are listed in the [device families](device-support-plan.md)
with what they show and operate. A documented specification version, a firmware
version and a checked device are separate facts; one does not imply the others.

<!-- site:end -->

## How changes are handled

| Change | Cloud | Local access |
| --- | --- | --- |
| Additional unknown field | Ignored; the known value is used. Weekly programs with unknown fields stay read-only. | Allowed where the schema permits it; otherwise the reading is invalid and the cloud value is shown. |
| New value of a known enum | The sensor shows "unknown", logs once without the value and counts it in diagnostics. | The reading is invalid; the cloud value is shown. |
| Different type (for example text instead of a number) | The entity shows no value; logged once without the value, counted as `changed_contracts_detected`. | The reading is invalid; the cloud value is shown. |
| Different unit of the same quantity (for example °F instead of °C, kPa instead of bar) | Value and unit come from the same reading; Home Assistant converts them to the unit shown. Adjustable values take their unit from the reading, so value and limits stay consistent. | Not comparable; the cloud value is shown. |
| Unit of another quantity or no unit | The sensor shows no value. | The reading is invalid; the cloud value is shown. |
| Declared error marker | No value. | Never supplied. |
| Changed shape of an important capability | A repair issue names the number of conflicts; everything else keeps working. | — |
| Writing | Only for controls with a reviewed contract (range, step, allowed values). A missing range (also a limit the cloud sends as NaN or infinity), another quantity or text instead of a number removes the write. | Read only on K40 gateways. An iCom gateway writes the same way as it reads, with the other way taking over when the first cannot (see [iCom local access](icom-local-access.md#writing)). |
| Firmware update while running | The firmware versions are read every 15 minutes; a change leads to one discovery after the next working cycle. Rate limits and the protection pause postpone it; a failed attempt is repeated after 5, 15 and 60 minutes and then every six hours, until one day after the first failure. New parts become entities; parts missing afterwards are searched again. | The polling plan is renewed; a K30/K40-class gateway below the minimum firmware 15.00.01 pauses the local access with the cause "firmware update required" (other gateways have no minimum). After updating the gateway, reload the integration to resume it. |
| Firmware different from the last start | Noted in diagnostics; the start-up discovery checks the capabilities anyway. | — |
| Parts missing after a start | Searched again on a schedule ([diagnostics](diagnostics.md)). | — |

The discovery after a firmware change reads the whole plant again, like a
start. A part that does not answer in that moment is unavailable until the
search for missing parts finds it again.

Diagnostics show these cases under `firmware_changes`, `discovery_recovery`,
`changed_contracts_detected` and the local reasons for using the cloud value.

## Regression captures

An anonymized capture is a real discovery result with its firmware. Gateway
IDs, serial numbers, UUIDs, module identifiers, network values and
user-defined names are replaced; measurements stay. The entities built from
each capture are pinned in a matching `.expected.json`. A code or firmware
change that alters them makes `tests/test_captures.py` fail and needs a
review before the expectation is regenerated.
