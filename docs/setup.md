# Setup guide

This guide walks through installation and sign-in step by step. No previous
knowledge of OAuth, APIs, or the PointT Cloud API is required.

**Bosch/Buderus Home Comfort**, formerly **Bosch/Buderus Heating**, connects
compatible Bosch and Buderus heating systems and supported additional cloud
appliances to Home Assistant. Detected devices and entities are created
automatically according to their reported capabilities.

The new display name is included in stable **0.8.2** and was introduced in
**0.8.2-beta.7**. Older 0.8.1 and
0.8.2-beta.6 installations still show **Bosch/Buderus Heating**. Both
names refer to the same repository and integration; update the existing entry.
Its saved title and custom device/entity names are retained. The instructions
below use the new project name; use the former name where the installed version
still displays it.

<!-- site:install -->

## Requirements

- Home Assistant 2026.5.0 or newer (older versions are not offered the
  integration);
- a compatible Bosch or Buderus heating system with an MX300, MX400, K30/K30RF,
  K40/K40RF, or another compatible PointT gateway;
- a working SingleKey ID account that is already connected to the heating app;
- a Home Assistant user account with administrator permissions;
- a computer with a current web browser;
- about ten minutes.

Enter the SingleKey ID password only on the official SingleKey ID website.
Neither Home Assistant nor this integration asks for that password.

Pairing a gateway, setting its passwords and accepting the terms of use stay
in the Bosch or Buderus app: they are one-time account steps, and a mistake
there can lock the access. Once the app is connected, the integration takes
over.

## Installation

The integration is in the community catalog. From Home Assistant 2026.11 on,
Home Assistant installs it through its built-in **Marketplace**; HACS can no
longer be installed there. Home Assistant 2026.5 to 2026.10 keeps using HACS.
Both use the same catalog and the same releases.

<a id="installation-with-the-marketplace"></a>

### Home Assistant 2026.11 or newer: Marketplace

1. Open **Settings → Marketplace**. Only administrators see it.
2. The first time, read the notice and select **I understand the risks and
   agree**, then **Continue**.
3. Enter **Bosch/Buderus** in the search field and open **Bosch/Buderus Home
   Comfort**. Check that the repository is
   `SoftwareSchmied/ha-bosch-buderus-heating`.
4. Select **Install**, check the suggested current version and select
   **Install** again.
5. The setup usually opens directly; continue with the choice of the
   connection in [Add the integration](#add-the-integration). If you close
   it, add the integration later as described there. Restart Home
   Assistant only if the Marketplace asks for it.

No GitHub account and no custom repository are needed.

German route: **Einstellungen → Marketplace → Bosch/Buderus Home Comfort →
Installieren**. The notice is confirmed with **Ich bin mir der Risiken bewusst
und stimme zu** and **Fortfahren**.

#### Moving from HACS

If the integration was installed through HACS, updating Home Assistant to
2026.11 or newer moves it to the Marketplace automatically when Home Assistant
starts. The integration, its entry, devices and entities stay as they are, and
future versions arrive through the Marketplace. Do not uninstall or reinstall
anything.

<a id="installation-with-hacs"></a>

### Home Assistant 2026.5 to 2026.10: HACS

#### HACS is not installed yet

1. Open the official
   [HACS installation guide](https://www.hacs.xyz/docs/use/download/download/).
2. Select the Home Assistant installation type and follow the instructions.
3. Restart Home Assistant.
4. Open **Settings → Devices & services → Add integration** and search for
   **HACS**.
5. Select **HACS** and complete the GitHub sign-in shown by Home Assistant.

HACS then appears in the Home Assistant sidebar.

<a id="install-boschbuderus-heating"></a>
<a id="install-boschbuderus-home-comfort"></a>

#### Install Bosch/Buderus Home Comfort with HACS

The integration is included in the default HACS catalog. Find it
using the search below; HACS will notify you about future updates.

1. Open **HACS** in Home Assistant.
2. Enter **Bosch/Buderus** in the **Search** field at the top.
3. Open **Bosch/Buderus Home Comfort**, or **Bosch/Buderus Heating** while the
   former name is still shown. Check that the repository is
   `SoftwareSchmied/ha-bosch-buderus-heating`.
4. Select **Download**.
5. Confirm the suggested current version.
6. Restart Home Assistant completely when HACS asks you to do so.

> [!NOTE]
> The HACS download installs the required files. **Bosch/Buderus Home Comfort**
> becomes available under **Settings → Devices & services** only after Home
> Assistant has restarted.

<a id="repository-does-not-appear-in-hacs-search"></a>

### Not found in the Marketplace or HACS search

The integration is listed in the community catalog. If it is missing from your
search results:

1. Search in the **Marketplace** (or **HACS**), rather than Home Assistant's
   **Add integration** dialog.
2. Clear any filters that limit the results, such as showing only installed
   repositories, and search for **Bosch/Buderus** or **Buderus**.
3. Check that the catalog can be reached. If the Marketplace or HACS reports a
   connection or GitHub limit error, wait for the indicated time and search
   again after the catalog has refreshed. In the Marketplace, connecting GitHub
   (shown with the error) raises that limit.
4. If it is still missing, include your Home Assistant version (and your HACS
   version on older Home Assistant) and any displayed error when
   [requesting help](#request-help).

The standard installation does not require a custom repository entry. If you
previously added this same repository manually as a custom repository, keep
using that installation; reinstalling the integration is not required.

### Deutsch: Installation

Ab Home Assistant 2026.11 installierst du die Integration über den
eingebauten **Marketplace**; HACS lässt sich dort nicht mehr installieren.
Home Assistant 2026.5 bis 2026.10 nutzt weiter HACS. Beide greifen auf
denselben Community-Katalog und dieselben Versionen zu.

1. Öffne **Einstellungen → Marketplace** (nur für Administratoren sichtbar).
   Beim ersten Mal bestätigst du den Hinweis mit **Ich bin mir der Risiken
   bewusst und stimme zu** und **Fortfahren**.
2. Suche nach **Bosch/Buderus**, öffne **Bosch/Buderus Home Comfort** und
   prüfe, dass das Repository `SoftwareSchmied/ha-bosch-buderus-heating` ist.
3. Wähle **Installieren**, prüfe die vorgeschlagene Version und wähle erneut
   **Installieren**.
4. Die Einrichtung öffnet sich meist direkt; sonst fügst du die Integration
   unter **Einstellungen → Geräte & Dienste → Integration hinzufügen** hinzu.
   Neu starten musst du nur, wenn der Marketplace dazu auffordert.

Ein GitHub-Konto oder ein benutzerdefiniertes Repository ist nicht nötig.
Hast du die Integration bisher mit HACS installiert, übernimmt Home Assistant
sie beim ersten Start nach dem Update auf 2026.11 automatisch in den
Marketplace; du musst nichts deinstallieren oder neu installieren.

Neue Versionen erscheinen unter **Einstellungen → Updates**. Nach einem
Update startest du Home Assistant neu; eine Reparaturmeldung erinnert daran
und kann den Neustart auslösen. Betas erhältst du nur, wenn du sie anforderst:
im Marketplace auf der Seite der Integration über das Drei-Punkte-Menü →
**Vorabversionen einschließen** → **Einschließen**, eine einzelne Version über
**Andere Version installieren**. Mach vorher ein vollständiges Backup.

<!-- site:add -->

## Add the integration

1. Open **Settings** in Home Assistant.
2. Go to **Devices & services** and open **Integrations**.
3. Select **Add integration** in the lower-right corner.

![Home Assistant integrations page with the Add integration button](images/setup/01-add-integration.jpg)

*The button is in the lower-right corner.*

4. Search for **Bosch/Buderus**, then select the name shown by the installed version.
5. Confirm the Home Assistant prompt with **OK**.
6. Choose how Home Assistant connects to the system:

   - **Cloud access** signs in to your account. It offers controls, time
     programs, holidays and system information.
   - **Cloud and local access** (recommended when both are possible) first
     sets up the cloud access and then continues directly with the local
     access to the gateway in your home network. With an iCom gateway it
     continues with the [iCom local access](icom-local-access.md); with a
     K40/K40RF or MX400 gateway with the local setup of that gateway.
   - **Local access only** sets up the system from its gateway in the home
     network, without an account. The local access of a K40/K40RF gateway
     only reads: no controls and no settings. It updates many readings more
     often and can add technical readings the cloud does not offer, such as
     the refrigerant circuit, pumps and internal signals. The system is shown
     under its gateway ID, with the manufacturer and controller model the
     gateway reports. An iCom gateway set up this way is read in full from the
     gateway and controlled through its local access
     ([without a cloud account](icom-local-access.md#without-a-cloud-account)).

   If the local setup is cancelled, the entry stays and a repair note asks to
   finish it with **Set up local access** in the entry's options. The cloud
   access can be added to a system set up with local access only later, in the
   same entry's options; the system is compared with the cloud first and then
   continues as the same system (see
   [adding the cloud later](source-selection.md#adding-the-cloud-later)).

For the cloud access:

![Setup prompt using the former Bosch/Buderus Heating display name](images/setup/02-start-integration.jpg)

7. Select the brand of the smartphone app that is already connected to the
   heating system:

   - **Bosch** when using the Bosch app;
   - **Buderus** when using the Buderus app.

The app determines this selection. The logo on the heat pump or indoor unit
alone is not sufficient.

<!-- site:sign-in -->

## Sign in with SingleKey ID

Home Assistant now shows a **SingleKey ID** link and an empty input field below
it.

**SingleKey ID is the same account used by the Bosch or Buderus app.** Sign in
with the same email address or mobile number and password as in the heating
app. No new account or additional Home Assistant password is required. The
setup dialog creates a new link for every sign-in attempt, so always open the
link directly from that dialog.

![SingleKey ID sign-in page for Buderus without entered account details](images/setup/03-singlekey-sign-in.jpg)

*The page may look slightly different depending on the selected brand, screen
size, and language. Enter the email address or mobile number of the existing
SingleKey ID account.*

**Short version** (the sign-in dialog shows the same six steps with small
sketches):

1. Keep the dialog open and open its **SingleKey ID** link in a new Chrome tab
   on a computer.
2. In that tab, press `F12` and open **Console**.
3. In the console settings (gear icon), turn on **Preserve log** and clear the
   **Filter** field.
4. Sign in with the SingleKey ID account of your heating app.
5. Right-click the blue app address in the red **Failed to launch** or
   **Connecting to** message and choose **Copy link address**.
6. Paste the complete address into the dialog and select **OK**. The whole
   console line works too; Home Assistant takes the address from it.

In Firefox, or when Chrome signs in with a saved passkey and shows no app
address, use the [network method](#network-method-firefox-and-chrome)
instead.

The detailed steps follow. Use Google Chrome on a computer for the steps below. Open Developer Tools
before signing in and keep its messages across page changes:

1. Keep the Home Assistant setup dialog open.
2. Open its **SingleKey ID** link in a new Chrome tab.
3. Press `F12` in the SingleKey ID tab.
4. Select **Console** at the top of Developer Tools.

   Open **Console settings** using the small gear on the Console toolbar and
   enable **Preserve log** (German: **Protokoll beibehalten**). This keeps
   messages when the sign-in page redirects. Clear the **Filter** field and
   select **All levels** so errors are not hidden.

   ![Sketch of the Console settings: the gear, Preserve log turned on and an empty Filter field](images/setup/04b-console-settings-sketch.png)

   *A simplified sketch: the gear opens the settings; turn on **Preserve log**
   and leave the **Filter** field empty.*

   ![Chrome Developer Tools with the Console tab highlighted](images/setup/04-chrome-console.png)

   *The highlighted **Console** tab may have a localized name in Chrome.*

5. Sign in with the same SingleKey ID account used by the heating app.
6. Complete all required sign-in steps.
7. After sign-in, the page may report **Are you having network problems? The
   request could not be completed.** This normally does not indicate a broken
   internet connection. Chrome was simply unable to open the smartphone app's
   redirect address.
8. Find the red message near the bottom of the Console that contains a blue
   app address. Depending on the Chrome version, it starts with **Failed to
   launch** or **Connecting to**.
9. The message contains a long blue address. Depending on the selected brand,
   it starts with one of these values:

   - Bosch: `com.bosch.tt.dashtt.pointt://app/login?code=...`
   - Buderus: `com.buderus.tt.dashtt://app/login?code=...`

   ![Chrome Console: right-click the app address and select Copy link address](images/setup/05-copy-link-address.png)

   *Markers **8** and **9** identify the app address and the correct context
   menu item. The one-time code is hidden in the screenshot.*

10. Right-click the blue address.
11. Select **Copy link address**. Do not open or send the link.
12. Return to the Home Assistant tab, leaving the setup dialog open.
13. Paste the complete copied address with `Ctrl+V` into **Complete redirect
    address**.
14. For security, the input may display dots instead of the address. This is
    expected.
15. Make sure the complete address was copied, not only the value after
    `code=`. Copying the whole message line instead also works: Home
    Assistant takes the app address from it, even with quotes or line breaks.
16. Select **OK**.

If the Console contains no matching message, use the
[network method](#network-method-firefox-and-chrome) or follow
[Chrome Console is empty or the redirect address is missing](#chrome-console-is-empty-or-the-redirect-address-is-missing).
Always use the redirect address from the same attempt as the currently open
Home Assistant setup dialog. An address from an older attempt is rejected for
security reasons.

> [!IMPORTANT]
> The redirect address contains a short-lived one-time code. Never publish it
> in a GitHub issue, chat, screenshot, or log.

<!-- site:gateways -->

## Select gateways

After successful sign-in, Home Assistant requests the gateways associated with
the account.

1. Select every gateway that Home Assistant should use.
2. If there is only one gateway and no other device, it is already selected.
3. For similarly named gateways, use the displayed last four characters to
   distinguish them.
4. Select **Submit**.

If the device list was loaded more than five minutes ago, Home Assistant asks
to load it again before saving. You stay signed in; select **Submit** and
choose the devices again.

**Bosch/Buderus Home Comfort** now appears as a configured integration. Open
**Devices** on its integration card to find the detected heating equipment and
entities. Devices can then be assigned to areas and dashboards.

<!-- site:local-k40 -->

## Set up the local access

The local access reads the system directly from a K40 or K40RF gateway in the
home network. I checked it with gateway firmware 15.00.01; older firmware
pauses the local access (see [compatibility](compatibility.md#checked-systems)).

1. Choose **Cloud and local access** when adding the integration, or add the
   local access later under **Configure → Connections → Set up local
   access**.
2. If the entry already has a system, choose it in **Choose the
   installation**: the heating system you connect locally, the heat pump or
   the boiler, not a wallbox or an air conditioner. The list shows the device
   names; if only one installation fits, it is preselected. **New system
   (gateway not in your account)** is only for a gateway that is not in your
   account; for a gateway that is, it would set the system up a second time.
   Without any system, this step does not appear.
3. Select the discovered gateway address or enter its IP address or hostname.
4. Confirm the gateway certificate when Home Assistant asks for it.
5. Sign in with the device label: enter **Login** and **Pass** from the label
   on the gateway. The login is shown as you type it; the pass field can be
   shown with its eye symbol. Spaces and line breaks at the start or end, for
   example from copying, are removed. Home Assistant does not save them.
6. Release the local sign-in on the gateway: press the Wi-Fi and wireless
   buttons together for 1 second, wait for the blue signal and continue within
   five minutes. After a typo, press the buttons again, because the gateway
   accepts a sign-in only within five minutes after the release. If the
   gateway keeps refusing the sign-in although the buttons were pressed, Home
   Assistant may not be in the same network (subnet) as the gateway, for
   example in another VLAN. Then get the token on a computer in the gateway's
   network and enter it with **Use an existing token**; reading works from
   any network, and the token does not expire.
7. Confirm the certificate once more. The gateway has its own certificate for
   the sign-in port 9442 and for the data port 9443, so this page can appear
   twice.

If the read check reports that the gateway's system information is not
complete yet, the gateway is still collecting it. This can take several
minutes; on a K40RF with firmware 15.00.01 it took about nine minutes during
the first local setup. Wait a few minutes and try the read check again; there
is no need to start over.

If Home Assistant shows more than one "Discovered" card for the gateway, open
the one of Bosch/Buderus Home Comfort.

The local access of a K40/K40RF gateway only reads. With the first local access of a system,
**Use local values for existing entities** is switched on, so existing
entities show the current local readings; a choice saved before stays. For a
system with an iCom access the option is on as long as no choice is saved.
Without the cloud, local readings are shown whatever this option says. Details
are in [operation without the cloud](operation-without-cloud.md).

### Keep the gateway's address stable

Many routers hand out a different IP address after a restart. The local access
then cannot reach its gateway until the address is updated. Give the gateway a
fixed address in one of two ways:

- **DHCP reservation:** reserve the gateway's current IP address in the
  router's device list. This works everywhere and is the recommended way.
- **Host name:** enter the gateway's host name instead of its IP address. The
  address step offers it when Home Assistant found the gateway in the network.
  This only helps if the computer running Home Assistant can resolve that name;
  if in doubt, use the reservation.

While the local access cannot reach its gateway, its status in **Configure →
Connections** repeats this tip. If the gateway announces itself at a new
address, the integration checks that address with one TLS handshake, without
sending the token. Only when the gateway presents exactly the certificate
confirmed during setup does a repair note offer to use the new address; see
[a new gateway address](local-setup-dialogs.md#a-new-gateway-address). The
address changes only after you confirm it there.

When Home Assistant finds a gateway in the network, it shows a discovery
notice. If you select **Ignore**, that notice stays ignored, also after a
restart; you can still add the local access from the entry's options.
Without any entry of this integration yet, the notice sets the gateway up with
**Local access only**: continuing creates an entry without a cloud and opens
its local setup, with the found address offered. With an entry, the notice asks
which existing setup the gateway belongs to.
A gateway that a saved local access already reaches (for example saved with a
host name while it announces an IP address) shows no notice: one TLS
handshake per announced home-network address, without a request or token,
shows the certificate confirmed during setup. The certificate seen is kept for
five minutes and compared with the saved accesses each time, so a removed
access no longer hides its gateway. After a local access is saved, an open
notice of its gateway closes the same way, also when the access uses a host
name or another address; a notice you have already continued stays. If the
check cannot run then (its limit of handshakes is reached or the gateway does
not answer), the notice stays open and you can dismiss it yourself.

<!-- site:operate -->

<a id="everyday-operation-in-the-development-version"></a>

<a id="everyday-operation-from-beta7"></a>

## Everyday operation since 0.8.2

The following controls are included since stable **0.8.2** and were introduced
in Beta.7. The older 0.8.2-beta.6 and 0.8.1 packages do not contain this dialog.
Update to the latest release through the Marketplace or HACS, restart Home
Assistant and reload the browser.

1. Open **Settings > Devices & services > Bosch/Buderus Home Comfort > Configure**.
2. Select **Operate appliance**. With several PointT gateways, select the
   appliance first.
3. Choose the heating-circuit, hot-water or system tab. Additional settings stay
   visible under **More settings**.
4. Edit the desired fields and select **Apply**. Wait for confirmation before
   treating an edit as applied. **Discard** or **Escape** discards unsaved edits.

The German route is **Einstellungen > Geräte & Dienste > Bosch/Buderus Home Comfort >
Konfigurieren > Anlage bedienen**. The dialog follows the profile language.
This is separate from **Connections**, where the gateway selection and polling
of an access are changed, and from **Search the system again**, which searches
the system once more (see [reconfiguration](reconfiguration.md)).

### Moving around in Configure

Since 0.9.0-alpha.6 every menu below the main menu of **Configure** ends with
**← Back**, which leads to the menu above it: **Connections** back to the
main menu, a single connection back to **Connections**. A finished action no
longer closes the dialog: after a saved connection setting, a removed
access, saved notification settings, a saved, changed or deleted holiday, a
saved heating or hot water schedule, a saved room controller switch point or
a planned search, the dialog returns to its menu and shows the result there,
so several things can be done in one session. The settings are saved at once,
as before; the dialog is closed with **X**. Input pages keep only their
submit button and **X**. A dialog that hands over to another one (signing in
again, adding a cloud access, setting up the local access) and every error
message end as before.

Seit 0.9.0-alpha.6 endet jedes Menü unterhalb des Hauptmenüs von
**Konfigurieren** mit **← Zurück**, das zum übergeordneten Menü führt:
**Verbindungen** zurück zum Hauptmenü, eine einzelne Verbindung zurück zu
**Verbindungen**. Eine abgeschlossene Aktion schließt den Dialog nicht mehr:
Nach einer gespeicherten Verbindungseinstellung, einem entfernten Zugang,
gespeicherten Benachrichtigungen, einem gespeicherten, geänderten oder
gelöschten Urlaub, einem gespeicherten Heiz- oder Warmwasserprogramm, einem
gespeicherten Schaltpunkt eines Raumreglers oder einer geplanten Suche kehrt
der Dialog zu seinem Menü zurück und zeigt dort das Ergebnis, sodass sich
mehreres in einer Sitzung erledigen lässt. Die Einstellungen werden wie
bisher sofort gespeichert; geschlossen wird der Dialog mit **X**.
Eingabeseiten haben weiter nur ihre Bestätigen-Schaltfläche und **X**. Dialoge,
die an einen anderen übergeben (erneut anmelden, Cloud-Zugang hinzufügen,
lokalen Zugang einrichten), und alle Fehlermeldungen enden wie bisher.

On the device page, tap the heating-circuit climate or hot-water entity to open
Home Assistant's native controls. Those controls write immediately. The original
controls for the heating mode, manual target and hot-water mode remain under
**Configuration**, with their IDs and custom names retained.
See the [heating guide](heating-controls.md) and
[PointT hot-water guide](pointt-hot-water.md) for supported operations and limits.

<!-- site:updating -->

## Updating

Home Assistant shows an available new version under **Settings → Updates**
(German: **Einstellungen → Updates**), on Home Assistant 2026.11 or newer
through the Marketplace, on older versions through HACS. Open it, read the
release notes, and select **Update**. Then restart Home Assistant; after a
Marketplace update a repair reminds you and can restart for you. Reload the
browser after an update that changes the dialogs. Reinstalling the integration
or deleting existing entities is not necessary.

<a id="beta-versions"></a>

### Test versions (pre-releases)

Betas are published as pre-releases and are only offered when you ask for
them:

- **Marketplace:** open **Settings → Marketplace → Bosch/Buderus Home
  Comfort**, select the three-dot menu and **Include pre-releases**, then
  confirm with **Include** (German: **Vorabversionen einschließen**,
  **Einschließen**). The update then appears under **Settings → Updates**.
  **Exclude pre-releases** turns it off again; an installed beta stays until a
  newer stable version is out. A single version is chosen with **Install
  another version** (**Andere Version installieren**).
- **HACS (Home Assistant 2026.5 to 2026.10):** open the integration in HACS
  and turn on **Show beta versions** when choosing the version.

Make a full Home Assistant backup first. Going back to an earlier version is
only safe by restoring that backup.

<!-- site:remove -->

## Removing the integration

1. Open **Settings → Devices & services** and select **Bosch/Buderus Home
   Comfort**.
2. Open the three-dot menu of the entry and select **Delete**. For a local
   access alone, **Remove access** in the options of the entry removes just
   that access.
3. After the last entry is deleted, Home Assistant 2026.11 or newer asks
   whether to also uninstall the integration from the Marketplace: select
   **Uninstall** to remove its files (or later in the Marketplace: three-dot
   menu → **Uninstall**). On older versions, remove it in HACS as well.
   Restart Home Assistant afterwards if asked.

What removal does and does not do:

- The entities, devices and the integration's own stored files of that entry
  (the inventory of known entities, faults, plant recordings, setup history)
  are deleted.
- The long-term statistics that Home Assistant has recorded for the entities
  stay in the database until you delete them under **Developer tools →
  Statistics**.
- The sign-in tokens saved in the entry are deleted with it. The integration
  sends nothing to the cloud for that; it does not sign you out of SingleKey ID.
- Tokens on the gateway are never revoked automatically (only the token of a
  sign-in that cannot complete, see
  [local enrollment](local-enrollment.md)). To revoke the token
  of a local access, turn on that choice in **Remove access** before you remove
  it (see [local enrollment](local-enrollment.md#tokens-on-the-gateway)).

### Deutsch: Integration entfernen

1. Öffne **Einstellungen → Geräte & Dienste** und wähle **Bosch/Buderus Home
   Comfort**.
2. Öffne das Drei-Punkte-Menü des Eintrags und wähle **Löschen**. Nur einen
   lokalen Zugang entfernst du mit **Zugang entfernen** in den Optionen des
   Eintrags.
3. Nach dem Löschen des letzten Eintrags fragt Home Assistant ab 2026.11, ob
   die Integration auch aus dem Marketplace deinstalliert werden soll:
   **Deinstallieren** entfernt ihre Dateien (später auch unter
   **Einstellungen → Marketplace** im Drei-Punkte-Menü → **Deinstallieren**).
   Bei älteren Versionen entferne sie auch in HACS. Starte Home Assistant
   danach neu, wenn es dazu auffordert.

Was das Entfernen bewirkt und was nicht:

- Die Entitäten, Geräte und die eigenen gespeicherten Dateien dieses
  Eintrags (Bestand bekannter Entitäten, Störungen, Anlagenaufzeichnungen,
  Einrichtungsverlauf) werden gelöscht.
- Die Langzeitstatistiken, die Home Assistant für die Entitäten aufgezeichnet
  hat, bleiben in der Datenbank, bis du sie unter **Entwicklerwerkzeuge →
  Statistiken** löschst.
- Die im Eintrag gespeicherten Anmelde-Token werden mit ihm gelöscht. Die
  Integration sendet dafür nichts an die Cloud; sie meldet dich nicht bei
  SingleKey ID ab.
- Token auf dem Gateway werden nie automatisch widerrufen (nur das Token einer
  Anmeldung, die nicht abgeschlossen werden kann, siehe
  [lokale Einrichtung](local-enrollment.md)). Um das Token eines
  lokalen Zugangs zu widerrufen, schalte diese Auswahl bei **Zugang entfernen**
  ein, bevor du ihn entfernst (siehe [lokale Einrichtung](local-enrollment.md#tokens-on-the-gateway)).

<!-- site:limitations -->

## Known limitations

- **Controls of a K40 need the cloud.** The local access of a K40 gateway only reads:
  it offers no controls and no settings. A change is sent only while the cloud
  answers, and it is read back; if that fails Home Assistant reports the change
  as failed and nothing is sent again by itself. An iCom gateway takes changes
  the same way as its readings and through the other way when the first cannot
  take them, also during a cloud outage (see
  [iCom local access](icom-local-access.md#writing)).
- **Fixed polling.** The cloud is read at fixed intervals per group of values
  (a cloud-friendly profile slows them down) so that the cloud's request limit
  is not reached. After repeated errors or a limit the integration pauses on
  its own (see [request behavior](request-behavior.md)). The local access has
  its own interval in the options.
- **Only what the gateway reports.** Entities exist for the resources the
  gateway reports, with the limits and values it reports. A resource that is
  missing, not writable or answers with an error gives no entity, and new
  functions are marked as expected but not tested where I could not test them
  on a real installation.
- **Heat counters dip while defrosting.** The produced heat of a heat pump falls
  briefly during a defrost; see [energy dashboard](entities.md#energy-dashboard).
- **One cloud access per Home Assistant.** A second cloud access, for example
  for a second account or a second house, cannot be set up yet, also not in
  another entry: its setup stops after the brand is chosen. Select more
  gateways and devices of the account under **Configure → Connections →** the
  cloud access **→ Search and select devices**.
- **Shown as cloud polling.** Home Assistant allows one connection class per
  integration, and this one is listed as *cloud polling*. A K40/MX400 or an
  iCom gateway also works with a local access only, without the cloud.
- **Requirements.** Home Assistant 2026.5.0 or newer, and a gateway that is
  connected to the account of the manufacturer's app for the cloud access.
  Pairing a gateway, setting its passwords and accepting the terms of use stay
  in the Bosch or Buderus app: they are one-time steps on the account, and a
  mistake there can lock the access. Once the app is connected, the
  integration takes over.

### Deutsch: Bekannte Einschränkungen

- **Bedienen eines K40 braucht die Cloud.** Der lokale Zugang eines K40-Gateways liest
  nur: Er bietet keine Bedienung und keine Einstellungen. Eine Änderung wird
  nur gesendet, solange die Cloud antwortet, und anschließend zurückgelesen;
  schlägt das fehl, meldet Home Assistant die Änderung als fehlgeschlagen und
  es wird nichts von selbst erneut gesendet. Ein iCom-Gateway nimmt Änderungen
  auf demselben Weg wie seine Werte an und über den anderen Weg, wenn der erste
  sie nicht annehmen kann, auch bei einem Cloud-Ausfall (siehe
  [lokaler iCom-Zugang](icom-local-access.de.md#schreiben)).
- **Feste Abfrageintervalle.** Die Cloud wird je Wertegruppe in festen
  Intervallen gelesen (ein Cloud-schonendes Profil verlangsamt sie), damit das
  Anfragelimit der Cloud nicht erreicht wird. Nach wiederholten Fehlern oder
  einem Limit pausiert die Integration von selbst (siehe
  [Anfrageverhalten](request-behavior.md)). Der lokale Zugang hat sein eigenes
  Intervall in den Optionen.
- **Nur, was das Gateway meldet.** Entitäten gibt es für die Ressourcen, die
  das Gateway meldet, mit den Grenzen und Werten, die es meldet. Eine Ressource,
  die fehlt, nicht schreibbar ist oder mit einem Fehler antwortet, ergibt keine
  Entität; neue Funktionen sind als erwartet, aber nicht getestet gekennzeichnet,
  wo ich sie an keiner echten Anlage testen konnte.
- **Wärmezähler fallen beim Abtauen kurz.** Die erzeugte Wärme einer
  Wärmepumpe sinkt beim Abtauen kurz; siehe
  [Energie-Dashboard](entities.md#energy-dashboard).
- **Ein Cloud-Zugang je Home Assistant.** Einen zweiten Cloud-Zugang, etwa für
  ein zweites Konto oder ein zweites Haus, kannst du noch nicht einrichten,
  auch nicht in einem weiteren Eintrag: Seine Einrichtung endet nach der
  Markenwahl. Weitere Gateways und Geräte des Kontos wählst du unter
  **Konfigurieren → Verbindungen →** Cloud-Zugang **→ Geräte suchen und
  auswählen** aus.
- **Als Cloud-Abfrage angezeigt.** Home Assistant erlaubt je Integration nur
  eine Verbindungsart; diese ist als *Cloud-Abfrage* (cloud polling)
  eingetragen. Ein K40/MX400- oder iCom-Gateway funktioniert auch nur mit dem
  lokalen Zugang, ohne Cloud.
- **Voraussetzungen.** Home Assistant 2026.5.0 oder neuer und für den
  Cloud-Zugang ein Gateway, das mit dem Konto der Hersteller-App verbunden
  ist. Ein Gateway koppeln, seine Passwörter festlegen und die
  Nutzungsbedingungen annehmen bleibt in der Bosch- oder Buderus-App: Das sind
  einmalige Schritte am Konto, und ein Fehler dabei kann den Zugang sperren.
  Ist die App verbunden, übernimmt die Integration.

<!-- site:troubleshooting -->

## Troubleshooting

### The new controls are missing or look different

- Check the installed integration version and its release notes. The PointT
  dialog, climate and hot-water entity described above are included since
  stable **0.8.2** and Beta.7. The published Beta.6 and 0.8.1 packages do not contain them.
- After installing a build that includes them, restart Home Assistant and
  reload the browser. Check disabled entities as well.
- Entities follow the resources offered by each circuit. A missing valid
  capability can prevent a combined entity from appearing; existing individual
  controls can still be available. The [heating guide](heating-controls.md)
  explains availability and automatic-mode limitations.
- A profile-language change translates dialogs but does not rename entities.
  Names follow the system language or a custom name; see the
  [language guide](resource-names-and-languages.md).

### Entities are "not provided" or unavailable after a restart

- **All entities unavailable after a restart:** if the cloud does not answer
  while Home Assistant starts, each cloud access starts its systems with the
  resources it found at an earlier start (at most 30 days since they were last
  confirmed). The entities exist but are
  unavailable until the cloud answers again; their values then return within
  one polling cycle, without a restart. The log shows a warning starting with
  `PointT start-up failed temporarily`.
- **All entities "not provided":** this happens only without such a saved
  inventory, for example right after installing or upgrading, or if the
  system has not answered successfully for more than 30 days. Home Assistant
  then retries on its own: the cloud access starts the system again about
  every minute (the setup of older entries is retried by Home Assistant). If
  the cloud refuses the data with HTTP 428, the wait grows instead, see
  [The cloud returns no data for a gateway](#the-cloud-returns-no-data-for-a-gateway-http-428).
- **Other cloud devices** (air conditioners, air purifiers, dehumidifiers or
  water heaters) do not hold back the start either. If they cannot sign in
  while Home Assistant starts, they connect in the background and their
  entities return once the connection is up; until then they are shown as
  "not provided". The log shows `Other cloud devices could not sign in during
  start-up`.
- **Some entities "not provided":** if parts of the system were missing after
  the start, the integration searches them again 5, 15 and 60 minutes later
  and then every six hours until one day has passed. The log names the missing
  parts as path templates. Since 0.9.4 parts that an earlier start read are
  searched every hour from the first hour on (as long as they were read
  within the last 30 days), and again with short gaps when the gateway
  answers after an outage, for example after a power cut of the heating
  system. A control
  missing for more than an hour shows a repair notice with its name and the
  time since when it is missing; it goes away by itself once the control is
  back. Reloading does not help while the gateway does not report the part.

Diagnostics show both under `startup_inventory` and `discovery_recovery` for
each gateway.

### A device that no longer exists

Since 0.9.0-alpha.6 a device of the integration can be deleted on its device
page (**⋮ > Delete**) once it has no entity left, for example a heating circuit
removed at the controller. A disabled entity and an entity that is no longer
provided count as well: delete those entities first (on the entity page or in
**Settings > Devices & services > Entities**), then the device. While the
device or a device connected through it still has an entity, Home Assistant
offers no Delete, so no entity setting gets lost. If the system reports the
device again, the next start creates it anew.

### Chrome Console is empty or the redirect address is missing

An empty Console does not show whether sign-in completed or the browser tried
to open the app address. It is not enough to identify an expired token.

1. Start a fresh sign-in attempt in Home Assistant. Keep that dialog open and
   open its **SingleKey ID** link in a new Chrome tab. Use this link rather
   than a bookmark or the general SingleKey ID website.
2. In the **SingleKey ID tab**, press `F12` and select **Console** before
   signing in. Open the small **Console settings** gear and enable
   **Preserve log**. Clear **Filter** and select **All levels**. Keep Developer
   Tools open while completing every sign-in step.
3. After the sign-in, SingleKey ID may show a page saying that you will be
   redirected, for example in about three seconds, and then nothing happens.
   Select the link or button on that page; only then does the app address
   appear in the Console. Do not copy the address of that page itself
   (`singlekey-id.com/...`): it is not the app address, and the dialog says
   so if it is pasted.
4. Look for **Failed to launch** or **Connecting to** and the
   `com.bosch...://` or `com.buderus...://` address. If it appears, use
   **Copy link address** and paste the full address into the still-open
   Home Assistant dialog.
5. Other browsers, for example Firefox or Edge, sometimes show no such
   message at all. Use the [network method](#network-method-firefox-and-chrome)
   there; it works in Firefox and Chrome alike. If Chrome signs in with a
   saved passkey, the Console may show only a blocked form submission
   (Content Security Policy), for example *Sending form data to
   'com.bosch…://app/login…' … blocked*, without a code. Use the network
   method or another browser then.
6. If no address appears, note the page displayed after sign-in. If it is the
   SingleKey ID account home page, follow
   [SingleKey ID home page appears after sign-in](#singlekey-id-home-page-appears-after-sign-in).
   Otherwise, [request help](#request-help) with your Chrome version, operating
   system, Home Assistant version and integration version, plus any visible
   page error. Mention whether Developer Tools was open before signing in.

Each Home Assistant sign-in attempt is valid for ten minutes. After that,
start a new attempt and use its new link. Do not delete an existing integration
entry to do this. If a rate-limit message asks you to wait, wait for that
interval before trying again.

When describing the page, share only its domain and path, omitting everything
from `?` or `#` onward. Do not share the app redirect address, sign-in codes,
tokens or account details. Check any screenshot for these details first.

**Preserve log** prevents messages from being cleared during page changes; it
does not guarantee that Chrome will produce the expected redirect message.
See the [Chrome documentation](https://developer.chrome.com/docs/devtools/console/reference#persist)
for the setting.

#### Deutsch: Keine Rückleitungsadresse in der Konsole

Eine leere Konsole allein zeigt nicht, ob die Anmeldung abgeschlossen wurde
oder der Browser versucht hat, die App-Adresse zu öffnen.

1. Starte in Home Assistant einen neuen Anmeldeversuch und öffne dessen
   **SingleKey ID**-Link in einem neuen Chrome-Tab. Lasse den Dialog in
   Home Assistant geöffnet. Verwende kein Lesezeichen und nicht die allgemeine
   SingleKey-ID-Webseite.
2. Öffne im **SingleKey-ID-Tab vor der Anmeldung** mit `F12` die **Konsole**.
   Aktiviere über das kleine Zahnrad der Konsolenleiste
   **Protokoll beibehalten / Preserve log**. Leere das Filterfeld und wähle
   **Alle Ebenen / All levels**. Lasse die Entwicklerwerkzeuge während der
   gesamten Anmeldung geöffnet.
3. Nach der Anmeldung kann SingleKey ID eine Seite zeigen, die eine
   Weiterleitung ankündigt, etwa in rund drei Sekunden, und dann passiert
   nichts. Wähle den Link oder die Schaltfläche auf dieser Seite; erst danach
   erscheint die App-Adresse in der Konsole. Kopiere nicht die Adresse dieser
   Seite selbst (`singlekey-id.com/...`): Sie ist keine App-Adresse, und der
   Dialog weist darauf hin, wenn sie eingefügt wird.
4. Suche nach **Failed to launch** oder **Connecting to** und der
   `com.bosch...://`- beziehungsweise `com.buderus...://`-Adresse. Kopiere sie
   über **Link-Adresse kopieren** vollständig in den offenen HA-Dialog. Die
   ganze Meldungszeile geht auch; Home Assistant entnimmt ihr die Adresse.
5. Andere Browser, etwa Firefox oder Edge, zeigen diese Meldung manchmal gar
   nicht. Nutze dort die [Netzwerk-Methode](#deutsch-netzwerk-methode); sie
   funktioniert in Firefox und Chrome gleich. Meldet sich Chrome mit einem
   gespeicherten Passkey an, zeigt die Konsole eventuell nur ein blockiertes
   Formular (Content Security Policy), etwa *Sending form data to
   'com.bosch…://app/login…' … blocked*, ohne Code. Nutze dann die
   Netzwerk-Methode oder einen anderen Browser.
6. Bleibt die Adresse aus, nenne bei einer Rückfrage die Chrome-Version,
   das Betriebssystem, die HA- und Integrationsversion sowie die nach der
   Anmeldung angezeigte Seite oder Fehlermeldung. Schreibe dazu, ob die
   Entwicklerwerkzeuge schon vor der Anmeldung geöffnet waren.

Ein Anmeldeversuch gilt zehn Minuten. Beginne danach mit einem neuen Link;
ein bestehender Integrationseintrag muss dafür nicht gelöscht werden. Halte
eine angezeigte Wartezeit ein. Teile von einer Webseitenadresse nur Domain
und Pfad ohne den Teil ab `?` oder `#`. Veröffentliche keine App-Rückleitungsadresse,
Anmeldecodes, Tokens oder Kontodaten, auch nicht in Screenshots.
**Protokoll beibehalten** erhält vorhandene Meldungen bei Seitenwechseln,
garantiert aber nicht, dass die erwartete Meldung entsteht.

### Network method (Firefox and Chrome)

The app address is also the target of a redirect that the browser records in
its **Network** tab. This works in Firefox and Chrome, also when the Console
shows nothing or only a blocked form submission (for example with a passkey
saved in Chrome).

1. Start a fresh sign-in attempt in Home Assistant. Keep that dialog open and
   open its **SingleKey ID** link in a new tab.
2. In that tab, press `F12` **before signing in** and select **Network**.
   Turn on **Preserve log** (Chrome: check box in the Network toolbar;
   Firefox: gear icon in the Network toolbar → **Persist Logs**), so the list
   is kept when the page changes.
3. Sign in with the SingleKey ID account of your heating app and complete all
   steps.
4. Type `callback` into the filter field of the Network tab and select the
   request `callback` with status **302**.
5. Under **Headers** → **Response Headers**, find `location`. Its value is
   the app address (`com.bosch.tt.dashtt.pointt://app/login?code=...` or
   `com.buderus.tt.dashtt://app/login?code=...`). Copy the complete value
   (Firefox: right-click → **Copy Value**; Chrome: select the value and copy
   it). The whole line `location: ...` works too.
6. Paste it into the still-open Home Assistant dialog and select **OK**.

The same rules apply as for the Console: use the address of the current
attempt only, within ten minutes, and never share it.

#### Deutsch: Netzwerk-Methode

Die App-Adresse ist auch das Ziel einer Weiterleitung, die der Browser im Tab
**Netzwerk** festhält. Das geht in Firefox und Chrome, auch wenn die Konsole
nichts oder nur ein blockiertes Formular zeigt (etwa mit einem in Chrome
gespeicherten Passkey).

1. Starte in Home Assistant einen neuen Anmeldeversuch, lasse den Dialog
   offen und öffne dessen **SingleKey ID**-Link in einem neuen Tab.
2. Drücke in diesem Tab **vor der Anmeldung** `F12` und wähle **Netzwerk**.
   Aktiviere **Protokoll beibehalten** (Chrome: Kontrollkästchen in der
   Netzwerk-Leiste; Firefox: Zahnrad der Netzwerk-Leiste → **Logs
   beibehalten**), damit die Liste beim Seitenwechsel erhalten bleibt.
3. Melde dich mit dem SingleKey-ID-Konto deiner Heizungs-App an und schließe
   alle Schritte ab.
4. Gib `callback` in das Filterfeld des Netzwerk-Tabs ein und wähle die
   Anfrage `callback` mit Status **302**.
5. Suche unter **Header** → **Antwort-Header** den Eintrag `location`. Sein
   Wert ist die App-Adresse (`com.bosch.tt.dashtt.pointt://app/login?code=...`
   oder `com.buderus.tt.dashtt://app/login?code=...`). Kopiere den ganzen Wert
   (Firefox: Rechtsklick → **Wert kopieren**; Chrome: Wert markieren und
   kopieren). Die ganze Zeile `location: ...` geht auch.
6. Füge ihn in den offenen HA-Dialog ein und wähle **OK**.

Es gelten dieselben Regeln wie bei der Konsole: nur die Adresse des aktuellen
Versuchs, innerhalb von zehn Minuten, und niemals veröffentlichen.

### SingleKey ID home page appears after sign-in

An address such as `https://singlekey-id.com/en-us/home` is not the required
sign-in result and must not be pasted into Home Assistant.

1. Return to the Home Assistant tab.
2. Open the **SingleKey ID** link shown in the setup dialog again. Do not open
   SingleKey ID from a bookmark or by manually entering its website address.
3. If the home page appears again, close the setup dialog.
4. Add **Bosch/Buderus Home Comfort** again and repeat sign-in with the newly
   generated link.

### Browser opens the heating app

Return to the browser and repeat sign-in on a computer. If the browser asks
before opening the app, select **Cancel**. Before the next attempt, press
`F12` and open the Console. Then copy the complete
`com.bosch...://` or `com.buderus...://` address from the **Failed to
launch** or **Connecting to** message as described above.

### Signing in with a tablet or phone does not work

Doing part of the sign-in on a tablet or phone and copying the address to a
computer is error-prone: the address may be cut off, come from an older
attempt or arrive after the attempt has expired. Do the whole sign-in on one
computer in one browser instead: open Home Assistant and the **SingleKey ID**
link from the dialog in the same browser, sign in, copy the `com.bosch...://`
or `com.buderus...://` address from the console and paste it straight away.

### Home Assistant reports an invalid redirect address

- Confirm that the complete address was pasted. Copy it from the red
  **Failed to launch** or **Connecting to** message in the Chrome console.
- The whole message line, for example `Failed to launch '…' because …`, can
  be pasted as it is; Home Assistant takes the app address from it.
- A code whose final `-1` was lost while copying is completed; the rest of
  the address must be complete.
- Only the code, without the address, is not enough: the address also carries
  the state of the current sign-in attempt, and Home Assistant checks it. The
  dialog says so if only a code is pasted.
- Do not use an address from an older sign-in attempt.
- If Home Assistant shows a new sign-in link, open that link and repeat sign-in.
- Confirm that the selected Bosch or Buderus brand matches the app.

Each sign-in attempt is valid for ten minutes. If it expires, Home Assistant
shows an explanation and a fresh SingleKey ID link. Open that new link and
repeat sign-in; an address from the previous attempt will not work. During
reauthentication, the existing integration entry and gateway selection are kept.
There is no need to delete the integration.

### SingleKey ID asks you to wait

If SingleKey ID limits sign-in requests, Home Assistant shows the remaining
wait in seconds. Wait for that interval and select **Submit** to obtain a new
sign-in link. Submitting early does not send another token request or extend
the wait. Without a usable wait time from the server, the pause is five minutes.

### The cloud access cannot be reached

Check the Home Assistant internet connection and wait briefly. If Home
Assistant displays **Retry gateway discovery**, select **Submit** again; no new
sign-in is required. The same applies when the step says that the cloud has
requested a pause: wait, then select **Submit**.

<!-- site:ts-sign-in -->

### The sign-in was lost or the log says the sign-in service did not answer

Two different messages are easy to mix up.

- **"the sign-in service did not answer"** (a warning, once per outage): the
  sign-in service of SingleKey ID did not answer, for example because the
  request timed out. It is no fault of the gateway and the integration does not
  count it for the gateway protection pause. The renewal repeats by itself after
  a short wait, and as long as the saved sign-in still works, nothing needs to be
  done. Earlier versions logged such an outage as a failed gateway request
  (`service_unavailable`).
- **"The sign-in service did not answer the token renewal started at …"** (a
  warning): the renewal request may have reached SingleKey ID, but no answer
  arrived. The message names the start time, how long the integration waited
  and how long the current access token is still valid; it contains no token.
  The integration tries once more with the same token after about 12 seconds.
  If that works, nothing needs to be done. A renewal that could not reach the
  sign-in service at all (no connection) is repeated up to twice after about
  8 seconds without a warning.
- **"SingleKey ID rejected the token refresh (HTTP 400, invalid_grant)"**: the
  saved sign-in is no longer accepted. This cannot repair itself, and Home
  Assistant asks for a new sign-in (a notification and the integration
  card under **Settings → Devices & services**). If the warning adds that the token "had already been presented
  before without a usable answer", the renewal had failed earlier (for example a
  timeout) and was then rejected; the list in the message and the diagnostics
  (`failed_before_rejection`) show how those attempts failed. If an earlier
  answer was lost (see above), **Settings → System → Repairs** also shows
  "Sign in again: an answer of SingleKey ID was lost": SingleKey ID most likely
  replaced the token in the answer that never arrived. That notice goes away
  after the new sign-in. A new sign-in is
  the way out in every case; do the whole sign-in on one computer in one
  browser, see [Signing in with a tablet or phone does not work](#signing-in-with-a-tablet-or-phone-does-not-work).
  The existing devices and the gateway selection are kept.

When you report a lost sign-in, attach the diagnostics file before signing in
again: it contains no credentials and shows these attempts.

#### Deutsch: Anmeldung verloren

Zwei verschiedene Meldungen werden leicht verwechselt.

- **„the sign-in service did not answer“** (Warnung, einmal je Ausfall): Der
  Anmeldedienst von SingleKey ID hat nicht geantwortet, zum Beispiel wegen einer
  Zeitüberschreitung. Das ist kein Fehler des Gateways und zählt nicht für die
  Schutzpause des Gateways. Die Erneuerung wird nach kurzer Wartezeit von selbst
  wiederholt; solange die gespeicherte Anmeldung noch gilt, ist nichts zu tun.
  Frühere Versionen haben so einen Ausfall als fehlgeschlagene Gateway-Anfrage
  (`service_unavailable`) protokolliert.
- **„The sign-in service did not answer the token renewal started at …“**
  (Warnung): Die Anfrage zur Erneuerung hat SingleKey ID vielleicht erreicht,
  aber es kam keine Antwort. Die Meldung nennt den Startzeitpunkt, wie lange die
  Integration gewartet hat und wie lange der aktuelle Zugriffstoken noch gilt;
  sie enthält keinen Token. Die Integration versucht es nach etwa 12 Sekunden
  einmal mit demselben Token. Klappt das, ist nichts zu tun. Eine Erneuerung,
  die den Anmeldedienst gar nicht erreicht hat (keine Verbindung), wird ohne
  Warnung bis zu zweimal nach etwa 8 Sekunden wiederholt.
- **„SingleKey ID rejected the token refresh (HTTP 400, invalid_grant)“**: Die
  gespeicherte Anmeldung wird nicht mehr akzeptiert. Das repariert sich nicht
  von selbst, Home Assistant fordert eine neue Anmeldung an (Benachrichtigung und
  Integrationskarte unter **Einstellungen → Geräte & Dienste**). Steht in der Warnung zusätzlich,
  dass das Token „bereits vorher ohne brauchbare Antwort vorgelegt“ wurde
  („had already been presented before without a usable answer“), war die
  Erneuerung vorher schon fehlgeschlagen (zum Beispiel durch eine
  Zeitüberschreitung) und wurde dann abgelehnt; die Liste in der Meldung und die
  Diagnose (`failed_before_rejection`) zeigen, wie diese Versuche ausgingen.
  Ging vorher eine Antwort verloren (siehe oben), zeigt **Einstellungen → System
  → Reparaturen** zusätzlich „Neu anmelden: Eine Antwort von SingleKey ID ging
  verloren“: SingleKey ID hat den Token sehr wahrscheinlich in der Antwort
  ersetzt, die nie ankam. Der Hinweis verschwindet nach der neuen Anmeldung.
  Eine neue Anmeldung ist in jedem Fall der Weg; führe die ganze Anmeldung an
  einem Computer in einem Browser durch (siehe oben). Die vorhandenen Geräte und
  die Auswahl der Gateways bleiben erhalten.

Wenn du eine verlorene Anmeldung meldest, hänge bitte die Diagnosedatei an,
bevor du dich neu anmeldest: Sie enthält keine Zugangsdaten und zeigt diese
Versuche.

<!-- site:ts-428 -->

### The cloud returns no data for a gateway (HTTP 428)

Typical for an iCom gateway (for example a KM200): no entities appear for the
gateway, **Settings → System → Repairs** shows "The cloud withholds the data
of this gateway", and the log says that the cloud refuses the data of a gateway
with HTTP 428 (precondition required).

The cloud answers the requests for the main data of the system (for example
`/system`, `/gateway` and `/heatingCircuits`) with status 428, although it
reaches the gateway. That points to a pairing of the gateway in the cloud that
is incomplete or no longer fits, for example after the personal password of the
gateway was reset or changed, not to a fault of the integration or of the
heating system.

1. Open the app the gateway is paired in, signed in with the same account as
   the integration, and check whether it shows current values of the gateway.
   The notice names that app: EasyControl (Bosch) or MyMode (Buderus) for a
   room controller, HomeCom Easy (Bosch) or MyBuderus (Buderus) for every
   other gateway, both names when the brand is not known.
2. Confirm any terms of use the app asks for; terms not confirmed yet may be
   a cause as well.
3. If the personal password of the gateway was reset or changed, remove the
   gateway in the app and add it again; the app asks for the personal password
   while adding it. A room controller that was reset to its factory settings,
   or whose password was changed, has to be paired again in the app as well.
4. Reload the integration (**Settings → Devices & services**, the three dots of
   the integration, **Reload**) to ask again at once. Otherwise it asks again
   by itself.

The integration does not ask every minute in this case: after the first refusal
it waits 5 minutes, then 15 and 30 minutes, and from then on one hour. The
notice disappears by itself as soon as data arrive, and reloading the
integration also ends the wait. If it does not help, open an
[issue](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues) and
attach the diagnostics: `cloud_data_access` shows the refusals and, if the
cloud sent one, a short error code, without passwords or identifiers (see
[Cloud data access](diagnostics.md#cloud-data-access)).

Since 0.9.3-beta.8, for an iCom gateway whose entry in the gateway list of
the cloud reports no personal password for the pairing in this account (an
empty field, or no field), **Repairs** shows "The cloud withholds the data of
this iCom gateway" instead. The pairing of an iCom gateway needs the device
password and the personal password, so the pairing is probably incomplete, or
the personal password was reset or changed on the gateway afterwards: remove
the gateway in the app and add it again; the app asks for the personal
password. If you do not know it, it can be reset on the system controller;
every other app or account that uses the gateway with the old password then
has to be paired again. The integration never sends a password, terms of use
or a pairing request itself.

Also since 0.9.3-beta.8, when the cloud refuses every main path of an iCom
gateway with 428, the integration reads 15 single readings of the system
(outdoor, supply and return temperature, pressure, the first heating and hot
water circuit) once in one bulk request, with each new attempt after the
pause. Readings that answer with data are used: their entities appear and the
notice goes. While the integration runs on these single readings, it reads
the main paths again once an hour in one request; once they answer with
data (an empty list is no data; for example after the pairing was fixed in
the app), it discovers the whole
system by itself, without a reload. If that discovery is refused with 428
again and the single readings get no answer (a timeout, a rate limit or only
empty values), the single readings in use stay, no notice appears and the
main paths are checked again an hour later. `cloud_data_access` shows what
the single readings answered and the hourly check (`leaf_probe`).

The cloud can also answer with HTTP 423 (locked): the password of the device
was changed. Then **Repairs** shows "The device password of this gateway was
changed", naming the app in the same way. Connect the device again in that
app; the integration never sends a device password itself. The pauses, the
end of the notice and the diagnostics are the same as for 428;
`cloud_data_access` shows the status of the last refusal (`428` or `423`).

#### Deutsch: Die Cloud liefert keine Daten für ein Gateway (HTTP 428)

Typisch für ein iCom-Gateway (zum Beispiel KM200): Für das Gateway erscheinen
keine Entitäten, unter **Einstellungen → System → Reparaturen** steht „Die Cloud
gibt die Daten dieses Gateways nicht frei“, und das Protokoll meldet, dass die
Cloud die Daten eines Gateways mit HTTP 428 (Precondition Required) verweigert.

Die Cloud beantwortet die Anfragen nach den Hauptdaten der Anlage (zum Beispiel
`/system`, `/gateway` und `/heatingCircuits`) mit Status 428, obwohl sie das
Gateway erreicht. Das deutet auf eine Kopplung des Gateways in der Cloud hin,
die unvollständig ist oder nicht mehr passt, zum Beispiel nachdem das
persönliche Passwort des Gateways zurückgesetzt oder geändert wurde, nicht auf
einen Fehler der Integration oder der Heizungsanlage.

1. Öffne die App, in der das Gateway gekoppelt ist, angemeldet mit demselben
   Konto wie die Integration, und prüfe, ob sie aktuelle Werte des Gateways
   zeigt. Der Hinweis nennt diese App: EasyControl (Bosch) oder MyMode
   (Buderus) bei einem Raumregler, HomeCom Easy (Bosch) oder MyBuderus
   (Buderus) bei allen anderen Gateways, beide Namen, wenn die Marke nicht
   bekannt ist.
2. Bestätige Nutzungsbedingungen, nach denen die App fragt; noch nicht
   bestätigte Bedingungen können ebenfalls eine Ursache sein.
3. Wurde das persönliche Passwort des Gateways zurückgesetzt oder geändert,
   entferne das Gateway in der App und füge es erneut hinzu; die App fragt
   dabei nach dem persönlichen Passwort. Ein Raumregler, der auf
   Werkseinstellungen zurückgesetzt oder dessen Passwort geändert wurde, muss
   ebenfalls in der App neu gekoppelt werden.
4. Lade die Integration neu (**Einstellungen → Geräte & Dienste**, die drei
   Punkte der Integration, **Neu laden**), um sofort erneut anzufragen. Sonst
   fragt sie von selbst wieder an.

Die Integration fragt in diesem Fall nicht jede Minute an: Nach der ersten
Ablehnung wartet sie 5 Minuten, dann 15 und 30 Minuten, danach eine Stunde. Der
Hinweis verschwindet von selbst, sobald Daten ankommen, und auch ein Neuladen
der Integration beendet die Wartezeit. Hilft das nicht, öffne ein
[Issue](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues) und
hänge die Diagnose an: `cloud_data_access` zeigt die Ablehnungen und, falls die
Cloud einen geschickt hat, einen kurzen Fehlercode, ohne Passwörter oder
Kennungen (siehe [Cloud-Datenzugriff](diagnostics.md#cloud-data-access)).

Seit 0.9.3-beta.8 steht bei einem iCom-Gateway, für dessen Kopplung in diesem
Konto die Gateway-Liste der Cloud kein persönliches Passwort meldet (ein leeres
Feld oder kein Feld), unter **Reparaturen** stattdessen „Die Cloud gibt die
Daten dieses iCom-Gateways nicht frei“. Die Kopplung eines iCom-Gateways
braucht das Gerätepasswort und das persönliche Passwort; die Kopplung ist
deshalb wahrscheinlich unvollständig, oder das persönliche Passwort wurde
danach am Gateway zurückgesetzt oder geändert: Entferne das Gateway in der App
und füge es erneut hinzu; die App fragt dabei nach dem persönlichen Passwort.
Ist es unbekannt, lässt es sich am Systemregler zurücksetzen; jede andere App
und jedes andere Konto, das das Gateway mit dem alten Passwort nutzt, muss
danach neu gekoppelt werden. Die Integration sendet selbst nie ein Passwort,
Nutzungsbedingungen oder eine Kopplungsanfrage.

Ebenfalls seit 0.9.3-beta.8 liest die Integration, wenn die Cloud alle
Hauptpfade eines iCom-Gateways mit 428 ablehnt, 15 einzelne Werte der Anlage
(Außen-, Vorlauf- und Rücklauftemperatur, Druck, erster Heiz- und
Warmwasserkreis) einmal in einer Sammelanfrage, bei jedem neuen Versuch nach
der Pause. Werte, die mit Daten antworten, werden verwendet: Ihre Entitäten
erscheinen, und der Hinweis verschwindet. Solange die Integration mit diesen
einzelnen Werten arbeitet, liest sie die Hauptpfade einmal pro Stunde in
einer Anfrage erneut; sobald sie antworten (etwa nachdem die Kopplung in der
App repariert wurde), erkennt sie die ganze Anlage von selbst, ohne Neuladen.
Lehnt die Cloud diese Erkennung erneut mit 428 ab und bekommen die einzelnen
Werte keine Antwort (Zeitüberschreitung, Ratenlimit oder nur leere Werte),
bleiben die verwendeten einzelnen Werte erhalten, es erscheint kein Hinweis,
und die Hauptpfade werden eine Stunde später erneut geprüft.
`cloud_data_access` zeigt, was die einzelnen Werte geantwortet haben, und die
stündliche Prüfung (`leaf_probe`).

Die Cloud kann auch mit HTTP 423 (Locked) antworten: Das Passwort des Geräts
wurde geändert. Dann steht unter **Reparaturen** „Das Gerätepasswort dieses
Gateways wurde geändert“, mit der App wie oben. Verbinde das Gerät in dieser
App erneut; die Integration sendet selbst nie ein Gerätepasswort. Pausen,
Ende des Hinweises und Diagnose sind dieselben wie bei 428;
`cloud_data_access` zeigt den Status der letzten Ablehnung (`428` oder `423`).

<!-- site:troubleshooting-2 -->

### The heating system is still loading or was not detected

Since 0.9.3-beta.7 **Settings → System → Repairs** may show "The heating
system is still loading" or "The heating system was not detected" for a
cloud gateway. The gateway reports that it has not finished loading the data
of the heating system (`/gateway/dataProcessing/status` other than
`completed`), or that it is still searching for a bus or has none
(`/system/bus` `Detecting` or `No_Bus`); "not detected" is shown first.
Until then values and controls may be missing. While a notice stands, the
integration reads both values with every regular update (every one or two
minutes) and removes the notice by itself; once loading is complete it
searches the system once more for parts that were missing. Check the
connection between the gateway and the heating system if "not detected"
stays. An empty status raises no notice, and room controllers and iCom
gateways keep their own handling.

#### Deutsch: Die Heizungsanlage wird noch geladen oder wurde nicht erkannt

Seit 0.9.3-beta.7 kann **Einstellungen → System → Reparaturen** „Die
Heizungsanlage wird noch geladen“ oder „Die Heizungsanlage wurde nicht
erkannt“ zeigen: Das Gateway meldet, dass es die Daten der Anlage noch lädt
oder noch einen Bus sucht bzw. keinen hat. Solange der Hinweis steht, liest die
Integration beide Werte bei jeder regulären Abfrage neu und entfernt ihn von
selbst; nach dem Laden durchsucht sie die Anlage einmal nach fehlenden Teilen.

### No gateway is found

- Open the official heating app and confirm that the system is online.
- Confirm that the correct SingleKey ID account was used.
- Confirm the selected brand.
- Compare the gateway with the
  [supported systems](compatibility.md#supported-systems-at-a-glance). If it
  is listed, create a bug report as described below.

### A new sign-in does not find every system

A new sign-in of the cloud access must use the same account as before; the
integration compares a hash of the account and refuses a different one. It is
accepted when at least one switched-on system or additional device of that
access appears in the account. Missing
ones stay configured but unavailable, and the repair note **Systems not found
in the cloud account** names them by their last characters. It disappears
when they appear in the account again.

If they were removed from the account, open **Configure → Connections →** the
cloud access, switch them off under **Use for systems and devices** and remove
them with **Forget deselected systems**; this works for gateways and
additional devices alike. Their devices and entities stay in Home Assistant
until you delete them. If a gateway was exchanged, keep it switched on: a
separate repair note offers to continue the system with its history.

A cloud access that has no system or device left can only sign in again with
the same account. If that is not possible, remove the cloud access and add it
again.

A sign-in that finds none of the switched-on systems and devices, or that
belongs to a different account, is refused, and the previous sign-in is kept.
When it finds none of them, the dialog shows a new sign-in link right away,
so you can sign in again with the right account.

### The local gateway certificate changed

The local access stops reading and the repair note **Local gateway
certificate changed** appears. If you know why, for example after a gateway
update or reset, open the entry's options, choose the local access and select
**Change local access**. Confirm the new certificate there and sign in again
with the device label, which is recommended. **Keep the current token** sends
the stored token to the device with the newly confirmed certificate; the
dialog warns about this first, so choose it only if you are sure that it is
your own gateway.

### The saved configuration cannot be read

If the entry does not start and reports that its saved configuration cannot
be read, nothing was changed. Restore a backup from before the problem, or
delete the entry and add the integration again.

### Integration is not shown in search

First determine where the search fails:

- **Not found in the Marketplace or HACS:** check the search term, active
  filters and catalog access as described under
  [Not found in the Marketplace or HACS search](#not-found-in-the-marketplace-or-hacs-search).
- **Installed but missing from Add integration:** restart Home Assistant
  completely. Then check **Settings → System → Logs** for a loading
  error involving `bosch_buderus_heating`.

## Request help

Attach the diagnostics of the entry, not those of a single device: **⋮** next
to the entry (under "Hubs") → **Download diagnostics**; the file name starts
with `config_entry-` (see [Download diagnostics](diagnostics.md#download-diagnostics)).

Always remove the following data before sharing diagnostics:

- redirect addresses and OAuth codes;
- access and refresh tokens;
- gateway IDs, serial numbers, and network identifiers;
- email addresses and other account data.

The rules for safe diagnostics are documented in
[Privacy and test data](privacy-and-fixtures.md).

Bug reports and feature requests can be submitted through the
[GitHub issue tracker](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues).
Include the Home Assistant version, integration version, gateway model, and
exact error message without attaching any of the secret or personal data
listed above.
