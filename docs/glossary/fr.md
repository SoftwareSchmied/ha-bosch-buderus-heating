# Glossary: French (`fr`)

Corrections to the French texts are welcome. They
use these terms consistently; a correction to one term usually applies to
every text that uses it. The base glossary is in
[`docs/translations.md`](../translations.md#glossary). Where Home Assistant
core already has a term, the translation uses it.

| English | French |
| --- | --- |
| heat pump | pompe à chaleur |
| heating circuit (HC) | circuit de chauffage (CC) |
| hot water (DHW) | eau chaude sanitaire, eau chaude (ECS) |
| extra hot water | eau chaude supplémentaire |
| heat generator | générateur de chaleur |
| heat source | source de chaleur |
| auxiliary heater | chauffage d'appoint |
| electric heater | résistance électrique |
| compressor | compresseur |
| outdoor unit | unité extérieure |
| defrost | dégivrage |
| heating (mode) | chauffage |
| cooling (mode) | rafraîchissement |
| supply (flow) temperature | température de départ |
| return temperature | température de retour |
| outdoor temperature | température extérieure |
| room temperature | température ambiante |
| setpoint | consigne |
| target temperature | température cible |
| operating mode, operation mode | mode de fonctionnement |
| schedule, time program | programme horaire |
| holiday | vacances |
| holiday period | période de vacances |
| away mode | mode absent |
| silent mode, low-noise operation | mode silencieux |
| thermal disinfection | désinfection thermique |
| ventilation | ventilation |
| brine | eau glycolée |
| refrigerant | fluide frigorigène |
| water softener | adoucisseur d'eau |
| system, installation (plant) | installation |
| appliance | appareil |
| room controller | régulateur d'ambiance |
| room device | module d'ambiance |
| radiator thermostat | tête thermostatique |
| zone | zone |
| fault | défaut |
| notification (from the appliance) | message |
| notification (in Home Assistant) | notification |
| sign-in | connexion au compte |
| sign in again | se reconnecter |
| gateway | passerelle |
| local access | accès local |
| cloud access | accès cloud |
| request, polling | requête, interrogation |
| polling profile | profil d'interrogation |
| cloud-friendly (profile) | léger pour le cloud |
| live values | valeurs en direct |
| reading, value | valeur mesurée, valeur |
| connection | connexion |
| certificate | certificat |
| firmware | micrologiciel |
| entity | entité |
| device | appareil |
| repair (Home Assistant) | réparation |
| diagnostics | diagnostic |
| options | options |
| reconfigure | reconfigurer |
| reauthenticate | se réauthentifier |
| wallbox | borne de recharge |
| electricity consumption | consommation d'électricité |
| energy | énergie |
| run time | durée de fonctionnement |
| modulation | modulation |
| volume flow, flow rate | débit |
| cylinder (DHW tank) | ballon |
| dew point | point de rosée |
| system pressure | pression de l'installation |
| photovoltaics | photovoltaïque |
| solar (thermal) | solaire thermique |
| switch point | point de commutation |
| summer/winter switching | commutation été/hiver |
| fan level | niveau de ventilation |
| Apply (button) | Appliquer |
| Comfort (preset) | Confort |

Room controller terms added in 0.9.0-alpha.5:

| English | French |
| --- | --- |
| radiator valve | vanne (de la tête thermostatique) |
| window open detection | détection de fenêtre ouverte |
| boost | boost |
| fireplace mode | fonction cheminée |
| radio device | appareil radio |
| optimum start | démarrage optimisé |
| temporary setpoint | consigne temporaire |
| heating curve base/end point | point de base / point final de la courbe de chauffe |
| night setback | réduction de nuit |
| energy history | historique d'énergie |
| event (calendar) | événement |
| locking / blocking fault | défaut verrouillant / défaut bloquant |
| whisper mode (radiator valve) | fonctionnement silencieux de la vanne |
| season mode | mode saisonnier |
| room influence | influence de la pièce |
| energy statistics, unit not confirmed | (kWh, non confirmé) |

System component terms added in 0.9.3-beta.6:

| English | French |
| --- | --- |
| plant kind | type d'installation |
| component, system components | composant, composants de l'installation |
| hybrid manager | gestionnaire hybride |
| fresh water station | station d'eau chaude sanitaire instantanée |
| component devices | appareils de composants |
| interface version (contract) | version de l'interface |

Control names write the group out like every other entity, for example
"Heating circuit 1 – Operating mode"; the abbreviation in brackets only
remains in the entity IDs of controls, which stay as before.

Product, standard and preset names stay as they are: Home Comfort, Eco,
Eco+, Boost, SG Ready, Smart Function, Power Guard, PV. "Comfort" is
translated. Brand names of manufacturers do not appear in labels.

Style: sentence case. Address the user with "vous", as Home Assistant does in French. French typography: a space before ":", ";", "?" and "!", quotation marks « ».
