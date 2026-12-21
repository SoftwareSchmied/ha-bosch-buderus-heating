# Holiday periods

I also support [older ICOM and WDDW2 formats](legacy-holidays.md). ICOM uses
whole-day slots without clocks or custom names. WDDW2 provides one on/off mode
without calendar dates. The clock and name instructions below describe the
modern holiday format.

Open the integration's **Configure → Manage holiday periods** dialog to create,
edit, or delete a holiday. New dates stay empty, clocks default to 08:00, and
saved periods retain their actual times. Opening these dialogs uses cached
integration data and makes no additional PointT requests. Notification
settings remain accessible from the integration's configuration dialog.

Creating and editing use the same form with the supported settings together.
The form saves directly without an additional action menu.
For an existing holiday, the red **Delete holiday period completely** button
at the bottom of the form
opens a confirmation with its saved name and dates. Opening the confirmation
does not save the current draft. Leaving the confirmation switch off returns
to editing with unsaved inputs intact. Deletion requires explicit confirmation.

Selecting an existing holiday opens the edit form directly. It shows the
saved name and dates together with the supported heating, hot-water,
ventilation, temperature, and circuit settings. A name field appears only when
the installation supports storing names.

The **Holiday periods** calendar remains an additional way to create periods
and change their names and dates or delete them. Its standard editor does not
include installation-specific heating settings.

When the gateway reports how many holidays it stores (on a K30/K40: the
holidays its `activeModes` can name, `hm1` to `hmN`), the holiday list says
so: "You can add up to N different periods." (with one place: "You can add only
one period."). Every entry of the list takes a
place, also one that cannot be read. When every place is taken, **New holiday**
explains the limit instead of opening the form, and a new holiday from the
dialog or the calendar is refused with a message before anything is sent.
Without a clearly reported number nothing is refused, and the gateway decides
as before.

Holiday support appears only when the connected gateway provides the required
PointT resources. The available settings may differ between installations;
the integration displays only options advertised by the current system.

Holiday times use the gateway's time zone, with Home Assistant's configured
zone as the fallback. A time zone supplied for an individual period takes
precedence for that period. The calendar and holiday sensors use the same
rules, including daylight-saving changes. Named zones are prepared
asynchronously when resource data changes, without additional cloud requests.

Holidays lie between 2000 and 2100. The dialog and the calendar refuse a
holiday with a day outside these years with their own message before anything
is sent, as such a holiday could not be read back. A stored holiday outside
these years, for example one with the open end 9999-12-31, counts as
unreadable; the other holidays of the list stay. A date with a one-digit
month or day (such as `2026-1-5`) is read like its two-digit form, also with
a time or 24:00; dates are always written with two digits.

## Create a holiday period

To choose installation-specific modes before creating a period, open the
integration's **Configure → Manage holiday periods** dialog and select
**New holiday**. Enter its name, dates, advertised modes and circuits on the
same form, then choose the form’s submit button. If several gateways
can create holidays, select the installation first. The **New holiday** option
follows your profile language, independently of the server language. A date-only gateway
uses date fields. There the end is the last day of the holiday, and a
holiday of one day has the same start and end; the calendar keeps its
exclusive end. The field of the last day offers the days from the first day
on and shows below it the length of the holiday and the day normal
operation returns, for example "Holiday duration: 3 days" and "Normal
operation from: Monday, November 4, 2030". With clock times the end field
shows when normal operation returns: at the end itself. These lines follow
your profile language and change while you pick the dates; the dates you
save stay as entered.

Both dates are initially empty. Select them explicitly; this avoids invalid
automatic date values in affected Home Assistant frontends. On installations
supporting clock times, separate start and end clocks default to **08:00** in
the installation's time zone. Both can be changed, including to **00:00**.
Editing an existing holiday shows its saved hours and minutes. Date and clock
inputs sit directly beside each other, including on narrow screens. A small
frontend module renders these native browser inputs and the delete button
inside the existing integration dialog. Both forms omit seconds, which are sent as 00 for entered times.
Times use 15-minute steps: minutes must be 00, 15, 30, or 45. The browser's
time picker offers quarter hours; a time typed in by hand, for example 22:38,
is rejected with a message at the affected field; choose an appropriate
quarter-hour time yourself. No automatic rounding takes place.
If an input needs correction, the dialog retains the name and dates you entered.
With clock times, an end before or equal to the start shows a specific error
at the end field. On a date-only gateway only an end before the start does:
an end on the start day is a holiday of one day.
Existing timestamps with nonstandard seconds remain unchanged when only
heating settings are edited.
The calendar also reports the quarter-hour requirement before sending a write.

Local times that do not exist or occur twice during a clock change are rejected
before sending a request. Choose a time outside the affected interval. PointT
holiday dates do not carry a UTC offset, so even an offset-aware calendar event
cannot distinguish the two occurrences of a repeated time. Periods can still
span a clock change when their start and end times are unambiguous.

The standard calendar dialog still supports creation when the usual defaults
are valid for this gateway. It never substitutes an unadvertised mode. Use
**Configure → Manage holiday periods → New holiday** if the defaults do not
fit your installation.


1. Open **Calendar** in Home Assistant.
2. Make sure **Holiday periods** is selected in the calendar list.
3. Select **Add event** or click the desired day or time in the calendar.
4. In **Calendar**, select **Holiday periods** if Home Assistant did not fill
   it automatically.
5. Enter a title and choose the start and end.
6. Leave **Repeat** set to **No repeat**. Leave **Location** and
   **Description** empty because PointT does not support these fields.
7. Select **Save**.

The integration sends the new period once and reads it back from PointT. Home
Assistant reports success only after the heating system has confirmed it.

A new period of the modern format initially uses conservative defaults (an
ICOM slot has its own, see
[ICOM dates, slots and settings](legacy-holidays.md#icom-dates-slots-and-settings)):
all advertised circuits, constant-temperature heating when supported, hot
water off, ventilation off when supported, and thermal disinfection on when
supported. The constant temperature is the one the gateway's holiday
configuration reports when it lies within the reported limits (a K40
reports 18 °C), otherwise 17 °C. Review these settings as described below.

## Configure heating, hot water, and ventilation

1. Open **Settings → Devices & services → Integrations**.
2. Find **Bosch/Buderus Home Comfort**. If several entries exist, use the one for
   the gateway that owns the holiday.
3. Select **Configure** on the integration entry.
4. Select **Manage holiday periods**.
5. Select the holiday period to open its settings.
6. Adjust the settings offered by the system:

   | Setting | Meaning |
   |---|---|
   | Apply to | Heating, hot-water, or ventilation circuits assigned to this holiday |
   | Heating | As Saturday, Constant temperature, Off, or Setback |
   | Constant temperature | Room target used only with Constant temperature; the range advertised by this gateway |
   | Hot water | As Saturday, Off, Eco+, Eco, Comfort, or Off with thermal disinfection |
   | Ventilation | As Saturday, Off, Fan level 1–4, or Demand |
   | Thermal disinfection | Whether thermal disinfection remains enabled during the holiday |

7. Select the form’s submit button.

The integration writes the configuration once and reads every field back.
The success message means that PointT returned the requested settings, not
merely that it accepted the request.

## Change the date, time, or name

1. Open the integration's **Configure → Manage holiday periods** dialog.
2. Select the holiday to open its details directly.
3. Change the prefilled name, start, or end. Heating settings can be adjusted
   on the same form. The name is optional: leave it empty, or clear it, to
   store the heating system's default name (expected, untested). An empty
   name is sent as an empty text where the gateway reports a name format,
   otherwise as null.
4. Choose the form’s submit button. If an input needs correction, the entered values remain
   in the form. Times use quarter-hour steps, with no automatic rounding.

A holiday stored without a fixed temperature stays changeable: the fixed
temperature is left out of the change unless you enter one. An empty heating
or hot water mode of a stored holiday counts as none and is left out of the
change as well; the mode the gateway then keeps is accepted.

With clock times the end is exclusive. For example, an all-day holiday from
August 1 through August 8 ends on August 9 at 00:00. On a date-only gateway
the end is the last day of the holiday, August 8; the list of holidays names
whole days from the first to the last day. For installations supporting clock
times, October 29 at 00:00 is sent as October 29 at 00:00, without conversion
to the previous day at 24:00 and without rounding to 23:45. Existing responses
using 24:00 are still read as the equivalent next-day 00:00.

Alternatively, open the event in **Calendar → Holiday periods**, select
**Edit**, and change its title, start, or end. Calendar views that support
drag-and-drop can also move or resize it. Keep **Repeat** set to **No repeat**.

Changing only the calendar details preserves the assigned circuits, heating,
hot-water and ventilation modes, thermal-disinfection setting, and constant
temperature. Home Assistant may attach a technical event identifier to an
ordinary edit; the integration handles that identifier without treating the
event as recurring.

Before creation or editing, the integration reads a complete current holiday
list. Edits merge only the fields changed in Home Assistant with that live
period, preserving changes made in the manufacturer app. Conflicting changes
to the same field stop the write; reopen the event and review its current
settings before submitting it again. Reading and writing are separate requests,
so an external edit during that brief interval cannot be excluded atomically.

If PointT returns different settings after a write, the integration displays
that actual holiday immediately. The dialog shows the requested and returned
periods and asks you to edit the existing entry. An HTTP acknowledgement alone
does not prove that every requested value was stored.

Creation is blocked when the live list already contains a holiday with the
same start and circuit selection, including an entry with a changed end time.
If creation remains unconfirmed, the dialog closes instead of offering another
submission of the same form. For the next ten minutes, a further creation
attempt for the same gateway only checks the unresolved request; after that,
the guard ends once a complete current list shows no entry the request could
have created. This also applies when switching between the options dialog
and calendar. Other gateways are unaffected. The unresolved-request guard is
kept in memory, so after a reload or restart only the current-list duplicate
check remains.
Check the manufacturer app before retrying a request whose result is unknown.

## Delete a holiday period

1. Open **Configure → Manage holiday periods** and select the holiday.
2. Press **Delete holiday period completely** at the bottom of the edit form.
   This opens confirmation without first saving form edits, including incomplete
   or invalid date changes.
3. Check the saved name and dates in the confirmation. With multiple gateways,
   the installation is shown too.
4. Select **Delete this holiday completely** and submit. Leaving the
   confirmation switch off returns directly to editing, preserving unsaved
   inputs.

Deletion removes the period from the heating system and the calendar. The
integration reads the current holiday list before deleting and rejects the
request if the selected period has changed since the confirmation was shown.
This adds one list read when deleting through the options dialog; opening the
menus or forms does not make additional cloud requests. An external change
between that read and the deletion cannot be excluded atomically.

Alternatively, open the event in **Calendar → Holiday periods**, select
**Delete event**, and confirm.

Deletion is also confirmed by reading the holiday list back from PointT.

## Limitations and troubleshooting

- Recurring events are not supported. A real recurrence rule or the
  **This and future events** range is rejected without writing anything.
- A single unreadable entry in the holiday list does not block creating,
  editing or deleting the other holidays. Such an entry is kept as it is: it
  is not shown in the calendar and cannot be edited in Home Assistant. A
  deletion is only confirmed once its entry is gone, also as an unreadable
  one. An entry without an ID of its own, or an ID listed twice, blocks all
  changes.
- Location and description are not stored by PointT.
- While a holiday or an extra hot water charge is active, the controls of the
  heating circuits and of the hot water stay usable and a change is sent as
  usual; the appliance can apply it only after the holiday has ended. The
  binary sensor **Holiday mode active** shows whether a holiday is running.
- A calendar event with clock times on a gateway that stores whole days
  only, and a changed title on a gateway that keeps no holiday name, are
  refused with their own message before anything is sent.
- If **Holiday periods** is read-only or **Manage holiday periods** is unavailable, the
  gateway has not supplied a current, complete write configuration. When
  the configuration offers exactly one of the date modes `date` and
  `dateTime`, that mode applies. Otherwise the first holiday of the list
  shows the format: a start with a date alone (`2030-08-01`) means whole
  days, anything else date and time; without a holiday, date and time on the
  15-minute grid apply (expected, untested). An unreadable option of a mode
  list leaves the other options; a configuration without a circuit or with invalid temperature
  limits still keeps the calendar read-only. If the gateway offers no
  circuits for its periods, the integration does not fill in modes or
  circuits the gateway did not report; the periods then stay read-only and
  can be changed in the app. Reload
  the integration and try again; unsupported systems remain safely read-only.
- During a short cloud outage the calendar keeps showing the last periods
  within their validity, but offers no changes. A change tried meanwhile is
  answered by Home Assistant itself as not supported, not with a message
  about the outage. Nothing is sent; try again once the cloud answers.
- Changes made in the app while the configuration dialog is open are preserved
  for fields you did not edit. Conflicting changes to the same field are
  rejected; reopen the dialog to review the current values.
- A failed or unconfirmed write is never retried automatically. Check the
  cloud connection and submit the change again only after reviewing the
  current period.
