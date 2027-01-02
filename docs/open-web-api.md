# Open Web API

<!-- site:key -->

## Get a key for the Open Web API

The Open Web API is a second way to reach K30/K30RF and K40/K40RF gateways
through the manufacturer's cloud, with a key of your own. You create the key in
the manufacturer's developer portal and paste it into Home Assistant. Not sure
which access suits your system? The page
[Which access suits me?](access-guide.md) asks three short questions.

### Before you start

- A K30/K30RF (MX300) or K40/K40RF (MX400) gateway. The Open Web API serves no
  other gateway (iCom, K21) and no other device (room controllers, air
  conditioners, wallboxes); the app account works with all of them.
- The system is registered in the heating app with your own SingleKey ID and is
  online. Both cloud accesses need this.

### Create the key

The labels of the portal are in English; this guide quotes them as the portal
shows them.

1. Open the [developer portal](https://developer.bosch-homecomfortgroup.com/) of the
   manufacturer.
2. Sign in with the same SingleKey ID as in the heating app. The account of the
   portal can be used right away.
3. Accept the terms of use if the portal asks for them: private use only, only
   your own systems or systems you may use, no setup for customers.
4. In the menu "Console", open "API Keys". An account can have up to 10 active
   keys.
5. Under "Create API key", enter a name in "Key name". "Read & write" is
   preselected:
   - choose "Read only" if Home Assistant should only show values
     (recommended);
   - keep "Read & write" only if Home Assistant should operate the heating
     (operating mode, room setpoint, hot water, absence).
6. Choose the validity: "7 days", "30 days", "90 days" (preselected),
   "180 days", "365 days" or "No expiry". "365 days" is recommended; the
   validity cannot be changed later. Then press "Create".
7. The green message "Copy your API key now. You will not see it again." means:
   copy the key now, it is shown only once.
8. Paste the key in Home Assistant and give the validity you chose (next
   section).

### Enter the key in Home Assistant

1. Under **Settings → Devices & services → Add integration**, choose
   **Bosch/Buderus Home Comfort**, then **Cloud access** or **Cloud and local
   access**.
2. Choose **With a key of my own (Open Web API, only K30/K40 = MX300/MX400)**.
   The next page names the gateway: **I have a K30/K40 and a key** opens the
   form, **I have a K30/K40: get a key step by step** shows the steps above,
   and with another device the dialog recommends the app account or the local
   access before you go to the portal.
3. Paste the key and choose its validity. Home Assistant checks the key; the
   check uses 1–2 of the daily requests. It never shows the key again.
4. If the key reaches several gateways, select the ones Home Assistant should
   use. A gateway that already belongs to another entry is only named.
5. With **Cloud and local access** and a K40, the setup of the local access
   follows ([local access of the K40](setup.md#set-up-the-local-access)). A K30
   has no local access.

The page [Add the integration](setup.md#add-the-integration) shows the other
ways. Every page of the dialog has **← Back**; closing it with X saves nothing.

### Validity and reminder

Home Assistant reminds you before the key expires: 30 days before the end of
the validity you entered, 14 days before for a validity of up to 90 days and 3
days before for a 7-day key. With **I don't know** it assumes 90 days from the
day you entered the key. A key with **No expiry** gets no reminder.

### Renew the key

A key ends with its validity, and you can revoke it at any time. When the portal
no longer accepts the stored key, Home Assistant asks for a new one: the entry
shows **Open Web API: new key needed**. Create a new key as described above and
enter it there (**Enter a new key**, or **Get a key step by step**). The
selected systems, their entities and their history stay.

Before the key expires, you can replace it in the settings of the access:
**Configure → Connections →** the Open Web API **→ Key**. The same form also
corrects the validity you entered.

### Revoke a key

In the portal under "API Keys", press the red trash icon at the end of the row
of the key and confirm with "Revoke" in the dialog "Revoke API key?" ("Cancel"
is preselected). The list shows "Name", "Access", "Created", "Expires" (a key
without expiry shows "Never") and "Status"; there you see the rights and the end
of the validity of each key.

Revoke a key you no longer use: after you replaced it, after you changed the
system to the app account or after you removed the access from Home Assistant.
Home Assistant reminds you of this when you replace or remove a key.

<!-- site:help -->

## Open Web API: limits, renewing the key, common problems

The Open Web API is a second way to reach K30/K30RF and K40/K40RF gateways
through the manufacturer's cloud, with a key of your own from the developer
portal. It can stand in when the local access is down and lets you change the
main heating settings. Each system uses one cloud access at a time; you can
change between the app account and the Open Web API at any time without losing
entities, history or automations. All programs with an Open Web API key of their
own on the same gateway share its daily requests, so the integration reads less
often than with the app account.

How to get a key: [Get a key for the Open Web API](#get-a-key-for-the-open-web-api).

### Which systems

| Gateway | Open Web API |
| --- | --- |
| K40/K40RF (MX400) | yes: alone, or with the local access (the values come from the local access, the settings through the Open Web API) |
| K30/K30RF (MX300) | yes: alone (a K30 has no local access) |
| K21/K21RF (MX210, MX220) | no: app account |
| iCom (KM200, IP module) | no, the Open Web API refuses this gateway: app account or local access |
| Room controllers, air conditioners, wallboxes, water heaters (WDDW2) | no: app account |

The table comes from the same data as the setup dialog. One entry can hold both
cloud accesses: the app account for room controllers, air conditioners or
wallboxes and the Open Web API for a K30/K40. Each system still uses only one
cloud access, and a gateway belongs to one entry only. The K30 and the K40 offer
the same settings; the developer documentation lists the differences of the two
specifications ([K30 and K40](architecture.md#k30-and-k40-in-the-open-web-api)).

### How often the values update

| | Standard | Cloud-friendly |
| --- | --- | --- |
| Open Web API alone: main values | about every 15 minutes | about every 30 minutes |
| Open Web API alone: slower values and settings | about every 60 minutes | about every 120 minutes |
| With the local access: values | as with the local access | as with the local access |
| With the local access: settings of the Open Web API | about every 30 minutes | about every 60 minutes |

The polling profile (**Standard** or **Cloud-friendly**) is set in the settings
of the access. A refresh you start yourself takes the place of the next regular
reading and adds no requests. Recordings (the history of energy and
temperatures) are read once a day.

### Daily requests

Each gateway accepts a limited number of requests per day through the Open Web
API; the specification of the manufacturer names 1,000 requests in 24 hours.
Other programs with their own Open Web API key on the same gateway count too.
The integration plans with at most 60 % of them for the Open Web API alone and
25 % with the local access, so other programs keep their part.

When few of the day's requests are left, for example because other programs
use many, the values update less often for a while. With less than 30 % left,
the main values come only every second time, a refresh you start reads only
the settings, and the recordings wait. With less than 15 % left, the main
values come every third time (with the local access the values come locally
only) and the settings at most once an hour. With less than 5 % left, nothing
is read until requests are free again. The usual intervals come back by
themselves. On a large system with many values the integration also sets
longer intervals when it starts, in steps of five minutes up to four times the
table above (for example main values every 20 minutes), so that it stays
within its share. The profile
**Cloud-friendly** needs about half the requests. When the requests of the day
are used up, the gateway answers with a pause; the integration waits until the
time the gateway names and continues by itself
([Cloud pauses](cloud-pauses.md)).

### Settings you can change

Up to 10 settings, depending on the system. A system that does not have a
setting answers that it does not know it; then there is no control for it. The
specification of the manufacturer sets how often each setting may change:

| Setting | At most |
| --- | --- |
| Hot water: extra hot water | 2 changes in 8 hours |
| Hot water: duration of the extra hot water | 2 changes in 30 minutes |
| Hot water: operating mode | 2 changes in 2 hours |
| Heating circuit: operating mode | 2 changes in 2 hours |
| Heating circuit: cooling operating mode | 2 changes in 2 hours |
| Heating circuit: manual room setpoint | 10 changes in 2.5 hours |
| Heating circuit: summer/winter threshold | 2 changes in 24 hours |
| Heating circuit: summer/winter switch mode | 2 changes in 24 hours |
| Auxiliary heater: operating mode | 1 change per hour |
| Absence | 2 changes in 30 minutes |

The integration counts nothing in advance; the table is for orientation. Each
change is sent once and read back after about 3 and 10 seconds; it is never
sent again on its own. Only when the gateway reports that a setting has no
changes left does the integration send no change of this setting until the time
the gateway names. The control then says **next change from** and the time.

A setting that the Open Web API offers only to read stays visible but is not
changeable through this access, for example the maximum supply temperature and
the settings of a variable tariff. A heating circuit in the operating mode auto
shows its target, and a change is refused with a message. Under the Open Web
API the thermostat offers no **Off**, because the value that Home Assistant
checks before switching off is missing there. The water heater changes its
operating mode and the extra hot water; its target temperature is shown but not
changeable.

A value that the Open Web API does not offer at all is unavailable under the
Open Web API, for example time programs, holidays, the heating and setback
temperature, the boost and open window detection switches of a heating circuit,
the start thresholds, the extra hot water setpoint and thermal disinfection of
the hot water, season switching, the settings of silent mode and the compressor
status (the state of silent mode, the remaining boost time and the open window
state stay). The same holds for a value that the Open Web API lists but your
gateway refuses. These entities keep their entity ID and history, and no
calculated value is created from such values. If the local access of a K40
delivers a value, it keeps showing it; with the app account everything is shown
as before. The integration asks a refused value again once a day; as soon as
the gateway delivers it, the entity shows it without a restart.

<!-- The list of the entities that are unavailable under the Open Web API
     follows here once its form is decided. -->

With a key that has only "Read only", the controls show their values. After the
first refused change they are not changeable through this access; a key with
"Read & write" makes them changeable again.

### Common problems

| What you see | Cause | What helps |
| --- | --- | --- |
| **The developer portal does not accept this key** (setup) or **Open Web API: new key needed** (later) | The key is incomplete, revoked or expired. | Create a new key and enter it ([Renew the key](#renew-the-key)). |
| **This key reaches no K30/K30RF or K40/K40RF gateway** | The account of the key has no such gateway, or the key was created with another SingleKey ID than the one of the heating app. | Check the system in the heating app; sign in to the portal with the same SingleKey ID. |
| **This key reaches none of the gateways of this access** | The new key belongs to another account than the previous one. | Check the menu "Gateways" in the portal; create the key with the same SingleKey ID. |
| **Checked too often in a short time** or **The developer portal asks for a pause** | Several checks of a key in a short time. | Try again after the time named. |
| Values pause for a while | The daily requests of the gateway are used up. | Wait; choose **Cloud-friendly**; check other programs with a key on the same gateway. |
| A control is not changeable through this access | A key with "Read only", or a setting the Open Web API offers only to read. | A key with "Read & write"; for other settings the app account. |
| An entity is unavailable under the Open Web API | The Open Web API does not offer this value, or your gateway refuses it. The integration asks a refused value again once a day. | The app account; on a K40 the local access, if it delivers the value. |
| **next change from** and a time | This setting has no changes left for now. | Change it after that time. |
| The gateway cannot be used | The Open Web API refuses this gateway (for example an iCom gateway). | The app account or the local access. |

The diagnostics show the requests of the day, the pauses and the errors per
category, without the key ([Diagnostics](diagnostics.md#open-web-api)).

### Home Assistant backups contain the key

Home Assistant stores the key in the configuration entry like a password. Every
backup of Home Assistant therefore contains it, as it contains the other
credentials. Keep your backups private.

If a backup or the key became known to others: revoke the key in the portal
right away ([Revoke a key](#revoke-a-key)), create a new one and enter it in
Home Assistant. Once the old key is revoked, the entry asks for the new one by
itself. The key never appears in the log or in the diagnostics.

### Change to the app account

Each system uses one cloud access. To move a system between the Open Web API and
the app account, open **Configure → Connections →** the access, then *Change
the cloud access of a system*. Choose the system and the new kind of access,
sign in or enter the key, and read the page *What changes*: which controls
become changeable, not changeable or lose their source, how often the values
update before and after, and which settings have limits. Confirm with
*Change now*. Entities, entity IDs, history and automations stay. One system
changes at a time.

If the previous access serves nothing else afterwards, the confirmation also
offers to remove it from Home Assistant. When you no longer need a key, revoke
it in the portal. If the new access shows no values within an hour, a notice
says so.

### Going back to an older version

An older version of the integration does not know the Open Web API. Before you
install an older version, change every system that uses the Open Web API back
to the app account and make a backup. Otherwise such a system shows no values in
the older version, and the log says that the configuration was saved by a newer
version. The page [Updating](setup.md#updating) shows how to install another
version.
