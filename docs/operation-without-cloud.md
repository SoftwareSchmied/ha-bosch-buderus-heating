# Cloud access, local access and operation without the cloud

## In short

A system can be connected in two ways:

- **Cloud access:** the sign-in of the manufacturer's app. It shows the
  system's readings and lets you operate it: modes, setpoints, hot water,
  time programs and holidays.
- **Local access** (K40/K40RF and iCom gateways): a direct connection to the
  gateway in your home network. On a K40/K40RF it **only reads**; an iCom
  gateway also takes changes of its controls through it. It updates many
  readings more often and can add technical readings the cloud does not offer,
  for example from the refrigerant circuit or pumps.

Using **both** is recommended. A reading that both deliver is shown once. With
the cloud running, it comes from the local access while its value is current
and **Use local values for existing entities** is on; otherwise from the
cloud. The option is on by default when a system gets its first local access
and when a system set up with local access only joins the cloud; a choice
saved before stays. For a system with an iCom access it is on as long as no
choice is saved, also for an access set up with an earlier version.
Anything you change is sent through the cloud. An iCom gateway is the
exception: its changes take the same way as its readings, and the other way
takes over when the first cannot take them ([writing](icom-local-access.md#writing)).

Without the cloud (switched off, a new sign-in needed, paused, rate-limited or
unreachable), a system with a local access always shows its readings from the
local access, whether the option is on or off, **read-only**: there are no
controls, time programs or holidays. An iCom gateway keeps its controls (not
time programs and holidays) through the local access while that is ready
([writing](icom-local-access.md#writing)). With the cloud access switched off
or removed, an iCom gateway with its local access on is read in full and
controlled through it, like [without a cloud account](icom-local-access.md#without-a-cloud-account);
switched off, the sign-in stays saved for the way back. When the cloud comes
back, it takes over the same entities; entity IDs and history stay.

| What you do | What you get |
| --- | --- |
| Set up with cloud and local access | full operation, readings updated often |
| Set up with local access only | readings only, no operation (an iCom gateway: the entities and controls of a cloud system, through its local access, [without a cloud account](icom-local-access.md#without-a-cloud-account)) |
| Switch the cloud access off | local readings continue, no operation (an iCom gateway with its local access on: full operation through it, the sign-in stays saved) |
| Remove the cloud access | local readings continue, no operation (an iCom gateway with its local access on: full operation through it) |
| Add the cloud access later | the same system gains its operation, entities and history stay |

## Details

| Situation | Where it is described |
| --- | --- |
| How a reading's source is chosen when both deliver it | [source selection](source-selection.md#rules) |
| Cloud access switched off, sign-in required or no answer | [when the cloud stops](source-selection.md#when-the-cloud-stops) |
| A system set up with local access only | [local access only](source-selection.md#a-system-set-up-with-local-access-only) |
| Adding the cloud access later | [adding the cloud later](source-selection.md#adding-the-cloud-later) |
| Removing the cloud access | [removing the cloud access](source-selection.md#removing-the-cloud-access) |
| A longer time without the cloud | [without the cloud for more than 30 days](source-selection.md#without-the-cloud-for-more-than-30-days) |
| Readings only the local access provides | [entities](entities.md#readings-only-the-local-access-provides) |
| Faults from the local error list | [faults](faults.md) |
| Setting up the local access | [setup](setup.md), [local setup dialogs](local-setup-dialogs.md) |
| Which gateways and firmware the local access supports | [compatibility](compatibility.md) |

## Without the cloud, in a little more detail

- **Shown:** current local readings, counters that continue from the last
  shown count (never backwards; with the local access only, a counter starts
  from its first local reading), and the faults the gateway's local error list
  reports, with their bell notification (same notification setting as with
  the cloud).
- **Not available:** all controls (modes, setpoints, hot water, extra hot
  water; except on an iCom gateway, see above), time
  programs, holidays, notifications that only the cloud sends,
  and readings only the cloud provides. Some state texts may be missing when
  the local answer does not list its allowed values.
- **Never shown as entities:** identifiers, addresses, names and network data
  of the gateway.
- **Requests:** showing the local readings sends nothing to the cloud. A
  cloud access that is switched on but cannot sign in or get an answer keeps
  trying as before.
