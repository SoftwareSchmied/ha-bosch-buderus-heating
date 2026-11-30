# Glossary: Portuguese (Portugal) (`pt`)

Corrections to the Portuguese (Portugal) texts are welcome. They
use these terms consistently; a correction to one term usually applies to
every text that uses it. The base glossary is in
[`docs/translations.md`](../translations.md#glossary). Where Home Assistant
core already has a term, the translation uses it.

| English | Portuguese (Portugal) |
| --- | --- |
| heat pump | bomba de calor |
| heating circuit (HC) | circuito de aquecimento (CA) |
| hot water (DHW) | água quente sanitária, água quente (AQS) |
| extra hot water | água quente extra |
| heat generator | gerador de calor |
| heat source | fonte de calor |
| auxiliary heater | aquecedor auxiliar |
| electric heater | resistência elétrica |
| compressor | compressor |
| outdoor unit | unidade exterior |
| defrost | descongelação |
| heating (mode) | aquecimento |
| cooling (mode) | arrefecimento |
| supply (flow) temperature | temperatura de ida |
| return temperature | temperatura de retorno |
| outdoor temperature | temperatura exterior |
| room temperature | temperatura ambiente |
| setpoint | valor de referência |
| target temperature | temperatura pretendida |
| operating mode, operation mode | modo de funcionamento |
| schedule, time program | programa horário |
| holiday | férias |
| holiday period | período de férias |
| away mode | modo ausente |
| silent mode, low-noise operation | modo silencioso |
| thermal disinfection | desinfeção térmica |
| ventilation | ventilação |
| brine | salmoura |
| refrigerant | fluido refrigerante |
| water softener | amaciador de água |
| system, installation (plant) | instalação |
| appliance | equipamento |
| room controller | regulador de ambiente |
| room device | unidade de ambiente |
| radiator thermostat | cabeça termostática |
| zone | zona |
| fault | avaria |
| notification (from the appliance) | mensagem |
| notification (in Home Assistant) | notificação |
| sign-in | início de sessão |
| sign in again | iniciar sessão novamente |
| gateway | gateway |
| local access | acesso local |
| cloud access | acesso à cloud |
| request, polling | pedido, consulta |
| polling profile | perfil de consulta |
| cloud-friendly (profile) | leve para a cloud |
| live values | valores em tempo real |
| reading, value | valor medido, valor |
| connection | ligação |
| certificate | certificado |
| firmware | firmware |
| entity | entidade |
| device | dispositivo |
| repair (Home Assistant) | reparação |
| diagnostics | diagnóstico |
| options | opções |
| reconfigure | reconfigurar |
| reauthenticate | autenticar novamente |
| wallbox | posto de carregamento |
| electricity consumption | consumo de eletricidade |
| energy | energia |
| run time | tempo de funcionamento |
| modulation | modulação |
| volume flow, flow rate | caudal |
| cylinder (DHW tank) | depósito |
| dew point | ponto de orvalho |
| system pressure | pressão da instalação |
| photovoltaics | fotovoltaico |
| solar (thermal) | solar térmico |
| switch point | ponto de comutação |
| summer/winter switching | comutação verão/inverno |
| fan level | nível de ventilação |
| Apply (button) | Aplicar |
| Comfort (preset) | Conforto |

Room controller terms added in 0.9.0-alpha.5:

| English | Portuguese (Portugal) |
| --- | --- |
| radiator valve | válvula (da cabeça termostática) |
| window open detection | deteção de janela aberta |
| boost | boost |
| fireplace mode | função lareira |
| radio device | dispositivo de rádio |
| optimum start | arranque otimizado |
| temporary setpoint | valor de referência temporário |
| heating curve base/end point | ponto base / ponto final da curva de aquecimento |
| night setback | redução noturna |
| energy history | histórico de energia |
| event (calendar) | evento |
| locking / blocking fault | avaria com rearme manual / avaria bloqueante |
| whisper mode (radiator valve) | funcionamento silencioso da válvula |
| season mode | modo sazonal |
| room influence | influência da divisão |
| energy statistics, unit not confirmed | (kWh, não confirmado) |

System component terms added in 0.9.3-beta.6:

| English | Portuguese (Portugal) |
| --- | --- |
| plant kind | tipo de instalação |
| component, system components | componente, componentes da instalação |
| hybrid manager | gestor híbrido |
| fresh water station | estação de AQS instantânea |
| component devices | dispositivos de componentes |
| interface version (contract) | versão da interface |

Control names write the group out like every other entity, for example
"Heating circuit 1 – Operating mode"; the abbreviation in brackets only
remains in the entity IDs of controls, which stay as before.

Product, standard and preset names stay as they are: Home Comfort, Eco,
Eco+, Boost, SG Ready, Smart Function, Power Guard, PV. "Comfort" is
translated. Brand names of manufacturers do not appear in labels.

Style: sentence case. European Portuguese spelling of the current orthographic agreement ("ação", "desinfeção", "ligação"). Address the user formally in the third person ("Introduza", "Verifique", "o seu"), as Home Assistant does in Portuguese.
