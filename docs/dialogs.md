# The settings dialog in detail

The **Configure** dialog of an entry keeps its pages short. This page
collects the details that the pages themselves leave out, and explains how
the dialog behaves.

## Moving through the dialog

- Every menu below the main menu ends with **← Back**. Every selection form
  under the main menu (holiday periods and the system for a new holiday,
  schedules, room controller schedules and the switch points of their days,
  room controller installer settings, operating the appliance, the token
  list of a gateway) offers **← Back** as
  its first choice, so the whole dialog does not have to be closed with X.
- Every settings form opened from a menu (for example **Connections →** an
  access **→ Fast reads (10 s)**, **Notifications**, **Search the system
  again** or **Wallbox**) ends with the switch **← Back without saving**.
  Switched on, the button of the form goes one step back, to that menu (with
  several wallboxes to their list), and nothing is saved. A confirmation left
  off, such as removing an access, leads back as well. The pages of a setup
  or a sign-in keep their own way through and end with X; the pages before
  the sign-in or the key have **← Back** (see below).
- A form opened from a selection ends with the same switch: a holiday or
  the holiday mode under **Manage holiday periods**; the week, a switch
  point, copying a day, the program type and resetting a room controller's
  hot water week under **Heating and hot water schedules**; the week of a
  program, a switch point, copying a day, a new, renamed, copied or deleted
  program and a special day under **Room controller schedules**; the new
  value under **Room controller installer settings**; and
  **Operate appliance**. Switched on, the button leads back to the selection the form
  was opened from (from a switch point to its day, from copying a day or
  from a program action to the week), and nothing is saved or sent. A
  selection with a single entry opens that entry at once (one system to
  operate, a single holiday mode); leaving it then leads to the main menu.
  A form with a field that starts empty and has to be filled in (a new
  holiday, a new switch point, a new special day) has no switch when it
  opens, because Home Assistant sends a form only with such fields filled
  in; X closes it. As soon as the form comes back filled in, the switch
  appears: after an input error, for a new switch point once a temperature
  is chosen instead of a level, and for a new special day back from its
  confirmation.
- A page that shows a change before it is sent (a schedule, a room
  controller switch point, copied days or a special day before and after,
  the program type, deleting the imported statistics, an installer setting
  of a room controller) ends with the same
  switch. Switched on, the button leads back to the form the change was
  entered in, still filled in with that change, so it can be corrected;
  nothing is sent. Deleting a holiday and fast reads near the load limit
  already lead back to their filled-in form when the confirmation is left
  off.
- Home Assistant's dialog has no back button of its own, and Esc belongs
  to Home Assistant, not to the integration: it never goes one step back.
  Depending on the Home Assistant version it does nothing or, in the main
  menu, closes the dialog. X always closes the whole dialog; what was
  saved before stays saved.
- Forms after which another form follows show **Next**; the form that saves
  shows the button that ends the step.
- A finished action (a saved setting, a written holiday or schedule, a
  planned search, a connection test) shows its outcome on a page of its own.
  **OK** returns to the menu the action came from, so several things can be
  done in one session.
- A room controller switch point is shown before and after the change, as
  for the heating and hot water schedules. Nothing is sent before **OK** on
  that page; the change is sent once and read back.

## Setting up: the first page and the guide

The first page of the setup offers **Cloud access**, **Cloud and local access
(recommended)**, **Local access only** and **Not sure which access? Click
here**. The guide shows the accesses with their pros and cons, asks three
optional questions (the device that connects the system to the internet,
whether the system is in the heating app, whether it is in the same home
network) and gives a recommendation: the recommended way first, the
alternatives below. One click leads into the setup of that way; what was
answered is not asked again. The guide sends no request. **← Back** leads from
every page of the guide to the first page. See
[Which access suits me?](access-guide.md).

## Setting up the Open Web API

- **Cloud access** and **Cloud and local access** first ask **How should Home
  Assistant sign in to the manufacturer's cloud?**: **With my app account
  (recommended)**, **With a key of my own (Open Web API, only K30/K40 =
  MX300/MX400)** or **← Back**. Both cloud ways need a SingleKey ID and the
  system in the heating app.
- The next page asks for the gateway: **I have a K30/K40 and a key** opens the
  key form, **I have a K30/K40: get a key step by step** shows the steps in the
  manufacturer's developer portal, and **My device is another one (iCom, K21)
  or I don't know** ends early and offers the app account or the local access
  only.
- **Enter the key** takes the key and its validity (7, 30, 90, 180 or
  365 days (recommended), no expiry, or I don't know). The check uses 1–2 of
  the daily requests; the key is never shown again. With only a K30 under
  **Cloud and local access** the page notes that a K30 has no local access;
  with a K40 the local setup follows.
- When the key reaches several gateways, **Select gateways** lists them; a
  gateway of another entry is only named. **← Back without saving** returns
  without keeping anything.

Every one of these pages has **← Back**; X closes the dialog and saves
nothing. See [Get a key for the Open Web API](open-web-api.md#get-a-key-for-the-open-web-api).

## Open Web API: new key needed

When the developer portal no longer accepts the stored key, Home Assistant
shows the entry under **Attention required**. Its dialog **Open Web API: new
key needed** offers **Enter a new key** and **Get a key step by step**. The
selected systems, their entities and their history stay
([Renew the key](open-web-api.md#renew-the-key)).

## The Open Web API under Connections

**Configure → Connections →** the Open Web API opens the menu of that access:
test the connection, switch it on or off, its systems, search gateways,
polling, replace the key or correct its validity, *Change the cloud access of
a system*, forget a gateway, remove the access and **← Back**. Its status line
names the state, the free daily requests and the end of the key's validity.
**Connections** offers to add a cloud access of each kind the entry does not
have yet. Changing the cloud access of a system shows the page *What
changes* before *Change now* (see
[reconfiguration](reconfiguration.md#change-the-cloud-access-of-a-system)).

## Language of the texts

Fixed texts, including the outcome pages, the connection test results, the
**Back** entries and the fixed choices such as a new system without the
cloud, follow the language of your user profile.

Some parts are built from current data and therefore follow the language of
the Home Assistant server: the list of accesses with their state, the status
line of one access, the weekly overview and the switch point names of a
schedule, and generic system names such as "Heating system 1". Home
Assistant gives a dialog no access to the profile language, and its
translations cannot hold a value that changes with the state.

## Names in selections

Systems are listed by the name of their device in Home Assistant (your own
name if you gave one). A system without a device in this entry, for example
one not set up yet, keeps its identifier, and two systems with the same name
get their identifier added. A room controller program is listed by its name;
its number only appears when it has no name or another program has the same
one. Devices of the second cloud service (for example a water softener) are
still listed by their identifier.

When the second cloud service does not answer (an outage, no answer in time or
a requested pause), the device search and **Connect cloud access** still list
the heating systems, as the first setup does: the dialog says that the other
devices could not be queried, offers no change of them, and keeps the devices
of that service that are selected now. Its pause never pauses the heating
cloud. Only when there is no heating system to list does the dialog end with
the reason (a requested pause is named as such).

## Signing in again

**Configure → Connections →** the app account **→ Sign in again** opens the
same SingleKey ID sign-in page as a new app account, in the same dialog. After
the sign-in, the account is checked as for a renewed sign-in under
**Attention required**: another account is refused and the previous sign-in
is kept. A renewed sign-in that waits under **Attention required** for this
access is closed once the sign-in in the dialog has worked. A device search
that finds the sign-in expired continues with the same sign-in page.

If you paste the address of a SingleKey ID page (`singlekey-id.com/...`)
instead of the app address, the dialog says so and the sign-in link stays
valid. See [setup](setup.md) for where to find the app address.

## Adding a local access

**Configure → Connections → Set up local access** adds a local access: to a
system that has none yet, or as a new system without the cloud. The main
menu offers it only while an entry has no access to list. A gateway that Home Assistant finds in the network while
entries exist can be added to one of them or set up as a new entry with local
access only. Its address is preselected in the local setup of the new entry,
also when other gateways are announced; any other address can still be chosen.

The local setup asks to confirm a certificate once per port. The second page,
for the data port after the sign-in, has its own title. Leaving the switch off
shows a note instead of the same page again; nothing is sent. The last page
saves with **OK**; to keep nothing, close the dialog.

## Local values for existing entities

While the cloud is running, this option decides whether existing sensors use
the local value of a reading that both accesses provide under the same
documented resource. Without the cloud (switched off, sign-in required,
paused, limited or unreachable), local values are always used. The option is
on by default for new setups with cloud and local access, and for a system
with an iCom access as long as no choice is saved; on an iCom access, changes
then go through the local access first, except holiday periods, time
programs, the gateway clock and the holiday of a heating circuit on a CAN bus,
which stay with the cloud.

When enabled, the local value is used as long as it is current. If the local
value is outdated or missing, the current cloud value is used; if both are
outdated, the sensor becomes unavailable. Energy, start and operating-time
counters use the local value too, but only change their source when every
shown count is at least the last shown count, so a source change never makes
them count backwards. Adjustable settings keep showing the cloud value while
the cloud answers; on an iCom access, changes go through the local access
first, as described above ([writing](icom-local-access.md#writing)). See
[source selection](source-selection.md).

## Local polling

The counts on the page show the state when the dialog was opened. The interval
is the target for live values. Settings, energy values and diagnostics are
read every 5 minutes and counters every 15 minutes, or at this interval if it
is longer; static details are read daily. A value becomes unavailable after
three missed intervals. Large resource sets can take longer. Cloud polling
stays independent. Readings that the cloud also provides are read locally at
least as often as in the cloud. See [local polling](local-polling.md).

When the local access reads the whole system (an iCom system without a cloud
account or with its cloud access switched off), the page and the access menu
count the readings of the system, and the access menu shows the time of its
last reading (#166). The page then has no interval: the system is read at fixed
intervals (see [without a cloud account](icom-local-access.md#without-a-cloud-account)).
The saved interval stays and applies once a cloud access reads the system.

## Fast reads (10 s)

A K40/MX400 local access can read up to ten chosen values every 10 seconds
instead of at the usual interval. The page proposes values of the heat pump,
hybrid system or boiler among the enabled entities (a value whose entity is
disabled by default, such as the compressor speed, only once it is enabled),
offers only enabled entities that show the local value of a live reading (no
controller signals), one per reading and the local one first, and lists chosen
values that cannot be read fast, with the reason. A saved value stays chosen
until you remove it, also while the gateway has not given it since the start
or does not give it right now; the page lists it as not read right now. It
also notes values not read since the start and how many more values **Use local
values for existing entities** would offer. It shows the load of the data point
track with the chosen values: from 80 % a confirmation is needed, above 100 %
the choice is refused; while the access does not run, the load cannot be worked
out and the choice is saved without this check. A changed choice needs no
restart. While the gateway answers slowly or pauses, or the data point track is
fully loaded, the values are read at the usual interval; the menu entry shows
which applies, or that none is read fast while the choice is on. Faster values add
rows to the Home Assistant database. See
[local polling](local-polling.md#fast-reads-10-s).

## Cloud polling profile

**Standard** reads current heating operating values every minute, settings
and energy values every 5 minutes and slower information every 15 minutes.
**Cloud-friendly** doubles these intervals. Active faults are checked every
minute with **Standard** and every two minutes with **Cloud-friendly**; a
maintenance or information message alone keeps the 5 minutes. The profile applies to the heating and wallbox
polling of the selected cloud access; additional cloud devices report changes
as messages. Sign-in, device checks and the confirmation after a change can
add requests outside this schedule. If a polling cycle takes longer than its
interval, the next one starts later. These intervals belong to the app
account; the Open Web API reads less often
([How often the values update](open-web-api.md#how-often-the-values-update)).

## System components

**Configure → System components** lists the components the systems of the
entry report, by their device name: the product name where the system
reports one, else the name of the place with the component name. The menu
offers the step once a system has reported its component list, or while the
setting is on. The list follows the language of the Home Assistant server.
**Show components as devices** (off by default) adds one device per
component below the gateway's device; it holds no entities and the entry is
not reloaded. Switching it off removes these devices again; the outcome page
names how many. See
[System components](system-components.md#component-devices-optional) and
[device presentation](device-presentation.md).

## Wallbox

With a wallbox the settings menu has the step **Wallbox**. It allows the
integration to authenticate before a start (off by default) and takes the
optional authentication name of the vendor app. Without this permission, the
start button stays unavailable on a wallbox that requires authentication.
**Read charging history** (off by default) reads the last charging session and
this month's grid and solar energy about every 30 minutes (60 minutes with
cloud-friendly polling). The form applies to one wallbox only; with more than
one wallbox the step first asks which. A wallbox added later starts with the
defaults. See [wallboxes](pointt-wallboxes.md).

## Reconfigure (older entries)

**Reconfigure** reloads the integration and performs a complete resource
discovery. Use it after a firmware update or when circuits, hot water
systems, heat sources or gateways have changed. **Standard** reads current
operating values every minute; **Cloud-friendly** reads them every two
minutes and all other changing values less often. Changing the app brand
requires a new SingleKey ID sign-in. An entry in the current format changes
these settings under **Connections** and searches again with **Search the
system again**. See [reconfiguration](reconfiguration.md).
