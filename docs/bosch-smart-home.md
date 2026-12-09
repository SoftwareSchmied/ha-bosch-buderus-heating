# Bosch Smart Home thermostats and the heating circuit

The Bosch Smart Home app can work together with a Buderus or Bosch boiler
behind an iCom gateway (for example a KM200): its radiator thermostats then
adjust heating circuit 1. The app shows this as a cooperation with Buderus and
offers two switches, which the German app calls *Komfortwärme* (comfort heat)
and *Energiesparfunktion* (energy saving function):

- **Comfort heat** adjusts the temperature of the heating circuit as soon as
  one thermostat is set higher than the heating circuit.
- **Energy saving function** adjusts it as soon as all thermostats are set
  lower than the heating circuit.

According to the app, both only work while time program 1 is selected and
active on the heating system.

## What Home Assistant shows

Bosch Smart Home has no value of its own on the gateway, such as a "heat
request". It changes the **temporary room setpoint** of heating circuit 1
(`/heatingCircuits/hc1/temporaryRoomSetpoint`). In Home Assistant this is the
sensor **Heating circuit 1 – Temporary room setpoint**, enabled by default.

| Value | Meaning |
| --- | --- |
| -1 | No temporary setpoint: the time program sets the temperature |
| Above the heating temperature of the circuit, for example 21 or 21.5 °C | Comfort heat requests more heat |
| Below it, for example 17 °C | The energy saving function lowers the temperature |

The values depend on how the thermostats are set; 21 and 17 °C are only
examples. The thermostat of the heating circuit in Home Assistant shows an
active temporary setpoint as its target, and its attribute
`temporary_override` is then `true` (see [temporary setpoint in automatic
mode](heating-controls.md#temporary-setpoint-in-automatic-mode)).

## How the boiler reacts

As observed on one boiler with a KM200: about one to two minutes after a
request, the **Heating circuit 1 – Supply temperature setpoint** rises and
the burner starts (**Heat source active**). About one minute after the request
ends, the burner stops. Home Assistant shows each change with the next reading
of these values, not at the same moment.

A burner start without a request from Bosch Smart Home is often a hot water
charge: the supply setpoint of the heat source (**Heat source supply
setpoint**, where the system reports it) then jumps, for example to 85 °C. The
start of a heating period in the time program also starts the burner.

## Keep the time program running

Comfort heat and the energy saving function only work while the heating
circuit follows its time program. In Home Assistant, leave the operation mode
of heating circuit 1 on automatic and do not switch it to manual, and do not
switch the **Active schedule** away from the program the app expects. In manual
mode, comfort heat and the energy saving function have no effect.

Bosch Smart Home and Home Assistant use the same value. A target you set on
the Home Assistant thermostat in automatic mode, or the button **Clear
temporary setpoint**, replaces what Bosch Smart Home has set, until Bosch Smart
Home sends a new value.

## Example: "Smart Home requests heat"

This template binary sensor is on while Bosch Smart Home asks for more heat
than the heating temperature of the circuit (the comfort level of its time
program). It is unavailable while one of the two values is missing, so a
restart or a cloud pause does not show a wrong state.

The entity IDs are examples; on your system they start with the name of your
device. Look them up in the settings of each entity (**Heating circuit 1 –
Temporary room setpoint** and the number **Heating circuit 1 – Heating
temperature**) and replace them.

```yaml
template:
  - binary_sensor:
      - name: "Smart Home requests heat"
        unique_id: smart_home_requests_heat
        # Example entity IDs: replace them with those of your system.
        availability: >-
          {{ has_value('sensor.boiler_heating_circuit_1_temporary_room_setpoint')
             and has_value('number.boiler_heating_circuit_1_heating_temperature') }}
        state: >-
          {% set requested = states('sensor.boiler_heating_circuit_1_temporary_room_setpoint') | float(-1) %}
          {% set comfort = states('number.boiler_heating_circuit_1_heating_temperature') | float(0) %}
          {{ requested >= 0 and requested > comfort }}
```

-1 (no temporary setpoint) is below 0 and keeps the sensor off. If your
heating circuit has no heating temperature, compare with a fixed value above
the one the energy saving function sets, for example `requested > 17`, and
leave the second entity out of `availability`.

The energy saving function can be shown the same way, with
`requested >= 0 and requested < comfort` as the state.

## More details

- [Temporary setpoint in automatic mode](heating-controls.md#temporary-setpoint-in-automatic-mode)
- [Heating and hot water schedules](heating-controls.md#heating-and-hot-water-schedules)
- [Buderus KM200 and other iCom gateways](systems/km200-icom.md)
- [Heating circuits in the entity catalog](entities.md#heating-circuits)
