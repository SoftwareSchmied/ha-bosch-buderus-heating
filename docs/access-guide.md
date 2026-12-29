# Which access suits me?

Home Assistant reaches your system through the manufacturer's cloud, through
your home network, or both. This page helps you choose; it asks the same three
questions as the setup dialog (**Not sure which access? Click here**) and gives
the same recommendation.

![Home Assistant reaches the gateway through the manufacturer's cloud (app account or Open Web API) or directly in the home network (local access).](images/access-overview.svg)

<!-- component -->

## The accesses

- **App account (SingleKey ID):** signs in through the manufacturer's cloud with
  the account of your heating app. Controls, time programs, holidays and system
  information; works with every gateway and device the heating app shows. It
  needs the system in the heating app and the internet.
- **Open Web API:** signs in through the manufacturer's cloud with a key of your
  own from the manufacturer's developer portal, independent of the app sign-in.
  Changes up to 10 main settings. Only K30/K30RF (MX300) and K40/K40RF (MX400);
  the system must be in the heating app as well. Values about every 15 minutes,
  no time programs and no holidays; all programs with a key of their own on the
  same gateway share its daily requests
  ([Open Web API](open-web-api.md#open-web-api-limits-renewing-the-key-common-problems)).
- **Local access:** reads in your home network, without the manufacturer's
  cloud. Updates many values more often and adds technical values. Only with
  K40/K40RF (MX400) and iCom; mostly shows values (an iCom gateway can also be
  controlled through it). No time programs and no holidays
  ([local access](operation-without-cloud.md)).

Each system uses at most one cloud access, alone or together with the local
access. That makes five ways: **app account and local access**, **Open Web API
and local access**, **app account**, **Open Web API** and **local access only**.

## Three questions

1. **Which device connects the system to the internet?** K40 or K40RF (MX400),
   K30 or K30RF (MX300), K21 or K21RF, an iCom gateway (for example KM200, IP
   inside, MB LAN 2 or an IP module), or I don't know. The model name is printed
   on the device itself.
2. **Is the system in the heating app?** Yes or no.
3. **Is the system in the same home network as Home Assistant?** Yes, no or I
   don't know. This matters only for a gateway with a local access.

An optional fourth question asks how Home Assistant should sign in to the
manufacturer's cloud: with the app account, with a key of your own or not at
all. Both cloud ways need a SingleKey ID. The answer only changes the order of
the alternatives, never the recommendation.

## The recommendation

| Device | In the heating app | Same home network | Recommendation | Alternatives |
| --- | --- | --- | --- | --- |
| K40/K40RF (MX400) | yes | yes | **app account and local access** | Open Web API and local access; local access only |
| K40/K40RF (MX400) | yes | no or I don't know | **app account** | Open Web API |
| K40/K40RF (MX400) | no | yes | **local access only**; to control the system through the cloud, register it in the heating app first | – |
| K40/K40RF (MX400) | no | no or I don't know | **app account** after you registered the system in the heating app | – |
| K30/K30RF (MX300) | yes | any | **app account** | Open Web API |
| K30/K30RF (MX300) | no | any | **app account** after you registered the system in the heating app | – |
| K21/K21RF | yes | any | **app account** | – |
| K21/K21RF | no | any | **app account** after you registered the system in the heating app | – |
| iCom | yes | yes | **app account and local access** | local access only |
| iCom | yes | no or I don't know | **app account** | – |
| iCom | no | yes | **local access only** | – |
| iCom | no | no or I don't know | **app account** after you registered the system in the heating app | – |
| I don't know | any | any | **app account**; it works with every gateway | – |

The Open Web API is never the first recommendation: the app account offers more
for the same systems. It is an alternative for a K30 or a K40, for example if
you prefer a key of your own or want a second way next to the local access.

## What each gateway supports

| Device | Local access only | App account and local access | Open Web API and local access | App account | Open Web API |
| --- | --- | --- | --- | --- | --- |
| K40/K40RF (MX400) | yes (reads only) | yes | yes | yes | yes |
| K30/K30RF (MX300) | no | no | no | yes | yes |
| K21/K21RF | no | no | no | yes | no |
| iCom | yes | yes | no | yes | no |
| Other devices of the app (air conditioners, wallboxes, room controllers, water heaters WDDW2) | no | no | no | yes | no |

The same table decides which ways the setup dialog offers; the compatibility
page shows it per gateway ([Supported systems at a glance](compatibility.md#supported-systems-at-a-glance)).

## Set up

- App account: [Add the integration](setup.md#add-the-integration) and
  [Sign in with SingleKey ID](setup.md#sign-in-with-singlekey-id).
- Open Web API: [Get a key for the Open Web API](open-web-api.md#get-a-key-for-the-open-web-api).
- Local access: [K40](setup.md#set-up-the-local-access) or
  [iCom](icom-local-access.md).
- Change later: each system can change its cloud access at any time, without
  losing entities, history or automations
  ([source selection](source-selection.md)).
