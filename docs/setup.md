# Setup in detail

The [Quick start](quick-start.md) covers the recommended path. This page covers every option.

_Screenshots come from a test Home Assistant with example data (no real Powerwall or account)._

- [Which connection and which sign-in?](#which-connection-and-which-sign-in)
- [Installation](#installation)
- [1. Find the gateway](#1-find-the-gateway)
  - [Which password?](#which-password)
- [2. Choose how to connect](#2-choose-how-to-connect)
  - [Register a new key (recommended)](#a-register-a-new-key-recommended)
  - [Tesla Fleet: your own developer app](#tesla-fleet-your-own-developer-app)
  - [Upload a key that is already registered](#b-upload-a-key-that-is-already-registered)
  - [Wi-Fi password only](#c-wi-fi-password-only)
  - [Cloud only (no local connection)](#d-cloud-only-no-local-connection)
- [Signing in to Tesla](#signing-in-to-tesla)
- [Registering with the Fleet API (developers)](#registering-with-the-fleet-api-developers)
- [Several Powerwalls](#several-powerwalls)

## Which connection and which sign-in?

The signed and Wi-Fi password connections use the gateway's local interface (TEDAPI). The **signed** one (also called *v1r*) adds a key that your Powerwall trusts, which unlocks local control. **Cloud only** uses Tesla's cloud instead, for a Powerwall that Home Assistant can't reach on the network.

| Connection | You get | You need |
|---|---|---|
| **Signed (v1r)**, recommended | Local readings, settings, battery dispatch, max backup, going off-grid | The gateway password, a Tesla sign-in **once** to register the key, and a few minutes at the Powerwall |
| **Wi-Fi password** | Local readings. Settings only through a cloud backup | The gateway password, and Home Assistant joined to the Powerwall's own Wi-Fi. No Tesla sign-in |
| **Cloud only** | Power, battery level, grid status and settings through Tesla's cloud. No local connection | A Tesla sign-in. See [Cloud only](#d-cloud-only-no-local-connection) |

For the signed connection, pick **one** of these sign-ins. They all do the same job:

| Sign-in | Best for | You need |
|---|---|---|
| **Tesla account** (Owner API) | Most people | Your Tesla account: a refresh token from a token app, or a browser sign-in. Free. |
| **Teslemetry** | Teslemetry subscribers | An access token from your Teslemetry plan |
| **Tesla Fleet** | People who already have a Tesla developer app | The app's Client ID and Client Secret |

The sign-in is needed **once**, to register the key. After that, local control never uses it. It stays as the optional [cloud backup](cloud-backup.md), which changes settings when the gateway can't be reached. *Fleet API* in these pages means Tesla Fleet or Teslemetry: both use Tesla's official Fleet API.

A gateway that refuses its customer login can still use the signed connection, without the login: see [Which password?](#which-password)

The signed connection can also have a **Wi-Fi fallback address**: the Powerwall's own Wi-Fi, used only when its home-network address stops answering. That's still the signed connection, not the Wi-Fi password one.

## Installation

### HACS (recommended)

1. In Home Assistant open **HACS**, search for **Tesla Powerwall TEDAPI**, open it and select **Download**.
2. **Restart Home Assistant.**

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=gouldjames&repository=ha-powerwall-tedapi-fork&category=integration)

Add it to HACS as a custom repository first: **HACS → ⋮ → Custom repositories**, `https://github.com/gouldjames/ha-powerwall-tedapi-fork`, type **Integration** (the button below does this). If you installed the upstream version from the HACS default store, remove it in HACS first; its setup stays in Home Assistant.

HACS tells you about new versions. Read the [CHANGELOG](../CHANGELOG.md) before you update.

### Manual

1. Download the latest [release](https://github.com/gouldjames/ha-powerwall-tedapi-fork/releases) and copy `custom_components/tesla_tedapi` into your Home Assistant `config/custom_components/` folder.
2. Restart Home Assistant.

## 1. Find the gateway

Go to **Settings → Devices & services → Add integration → Tesla Powerwall TEDAPI**. If Home Assistant has already spotted the gateway on your network, it's listed under **Discovered**; select **Add** there instead.

- **Search my network** scans your network for Tesla gateways (about 20 seconds) and lists what it finds, or
- **Enter the gateway address** yourself. Your router lists the gateway as `teslapw_…`.
- **Cloud only** skips the gateway altogether: see [D. Cloud only](#d-cloud-only-no-local-connection).

Then enter the **gateway password**. The signed and Wi-Fi password connections need it. It is checked straight away, so a wrong password or address is reported here, not after the Tesla sign-in. (With **Signed connection without the customer login** ticked there is no login to check it with; it is then checked only at a Wi-Fi fallback address.)

### Which password?

| Your system | Gateway password | Customer password |
|---|---|---|
| Most Powerwalls | The whole password on the QR sticker inside the Powerwall's cover (Powerwall 3: behind the front glass, lower left). | Leave empty. |
| Powerwall 3 with a Backup Gateway 2 | The sticker inside the Powerwall 3 itself: the Backup Gateway 2's own password is refused. If you can't reach the sticker, your installer or Tesla support can give you the password. | Leave empty. |
| Backup Gateway 1 (part number `1118431-…`) | Usually the **Legacy password** set in the Tesla One app, not the sticker password. Setup recognises this gateway by itself. | Leave empty. |
| The gateway no longer takes its default password (some do since firmware 24.36; setup says so) | The sticker password. On a Backup Gateway 1: the password you set in the Tesla One app. | A customer password of your own, set in the Tesla One app. If you can't set one, use the signed connection without the customer login (last row). |
| The customer login password was changed (by an installer, or on an older firmware's web page) | The sticker password. It's then used only for the Powerwall's Wi-Fi, and checked at the Wi-Fi fallback address if you enter one and it answers. | The changed password, used as it is. |
| The customer password was changed and nobody knows it | The sticker password, with Home Assistant connected to the Powerwall's own `TeslaPW_…` Wi-Fi and `192.168.91.1` as the gateway address. Setup then offers three ways on: the **Wi-Fi password** connection (monitoring; settings through a Tesla account), a signed connection without the customer login (next row), or going back to enter the customer password. | Leave empty. |
| The same, and you want the signed connection (local control) | The sticker password. Tick **Signed connection without the customer login**, or choose it in the menu after a refused login on the Powerwall's Wi-Fi. The key alone is used and nothing logs in. | Leave empty (it's ignored). |

**Without the customer login** the gateway doesn't give its energy counters. The lifetime and daily energy sensors, the two *(net)* battery sensors, **Grid counter check**, **Own use energy** and **Battery round-trip efficiency** aren't created, and energy flows aren't filled in after a gap. Power, battery level, alerts, packs, energy flows, settings and battery dispatch work.

- *Choose how to connect* then offers only **Register a new key** and **Upload a key**.
- The connection needs the gateway's ID (DIN), which the gateway only tells after a login. Setup takes it from the Powerwall's Wi-Fi or from the Tesla sign-in. Only after a key upload with neither does it ask: enter the gateway's part number and serial number joined by two dashes, for example `1707000-11-J--TG123456789012`. The Tesla app and the gateway's label show both.
- If the gateway insists on the login, setup says so; on a running entry Home Assistant asks for the password.
- To use the login again, untick the box under **⋮ → Reconfigure**, or choose **Enter the gateway password again** when Home Assistant asks to reauthenticate. The energy sensors then appear.

Enter the whole password: Home Assistant logs in with its last 5 characters and, if the gateway refuses them, with all of it, so the whole password works either way. Tesla One is Tesla's app for installers, and in some regions only certified installers can sign in: ask your installer if you can't.

**Wi-Fi fallback address** (optional, signed connection only): `192.168.91.1` if Home Assistant can also reach the Powerwall's own Wi-Fi network. Readings then switch to it when the home-network address stops answering. Leave it empty otherwise (it's empty unless you enter it).

<details>
<summary>Screenshots: finding the gateway</summary>

<img src="images/setup-01-find-gateway.png" alt="Start: enter the address, search the network, or cloud only" width="640">

<img src="images/setup-02-scan-results.png" alt="Network search results" width="640">

<img src="images/setup-03-gateway.png" alt="Gateway address and password" width="640">

<img src="images/setup-03a-gateway-no-login.png" alt="The end of the same form: customer password and the signed connection without the customer login" width="640">

</details>

**You don't need to reserve the gateway's IP address.** When your router gives it a new address, Home Assistant notices the gateway (DHCP discovery) and updates the address if it recognises the gateway's network (MAC) address and the gateway presents the TLS certificate it had at its old address. It learns the MAC address the first time it sees the gateway at its current address, or when you add a discovered gateway with its password, and the certificate each time the integration loads and reads the gateway there. Your password is never sent to a newly discovered device. If the gateway moves before its certificate is known (just after updating to this version), a repair asks you to set the new address under **Reconfigure**; a fixed address or DHCP reservation avoids that.

## 2. Choose how to connect

<img src="images/setup-04-access.png" alt="Choose how to connect" width="640">

| | Signed (paths A and B) | Wi-Fi password (path C) |
|---|---|---|
| Readings | ✅ local | ✅ local |
| Change mode, reserve, grid charging, export | ✅ local (cloud backup if set up) | ☁️ only through a [cloud backup](cloud-backup.md) |
| Battery dispatch, max backup, go off-grid | ✅ | ❌ |
| Reaches the Powerwall at | Home-network address, or its Wi-Fi | Its Wi-Fi only (Home Assistant must join `TeslaPW_…`) |

**Signed is recommended.** It works over your normal home network, so you don't need a second Wi-Fi adapter on the Home Assistant host.

### Why a Tesla account to register a key?

A new key is registered by one command sent through Tesla's cloud; the Powerwall then waits for you to confirm it at the unit. The Powerwall does accept a key sent over its own Wi-Fi with just the gateway password, but in a test (Powerwall 3, firmware 26.34.1) a key added that way never verified. Keys only verify when they are registered through Tesla's cloud.

After the key is verified, **local control never uses the Tesla account**. Nothing is exposed to the internet. The account is then only used as the optional [cloud backup](cloud-backup.md).

Any of the [three sign-ins](#which-connection-and-which-sign-in) can send the registration, in path **A**. If you registered a key yourself with `python -m pypowerwall register`, upload it with path **B**.

### A. Register a new key (recommended)

1. **Sign in**, one of:
   - **Tesla account (Owner API):** a refresh token or a browser sign-in ([how](#signing-in-to-tesla)).
   - **Tesla Fleet:** your own developer app ([below](#tesla-fleet-your-own-developer-app)).
   - **Teslemetry:** an access token from the [Teslemetry console](https://teslemetry.com/console), with the energy permissions. It's used as it is and never refreshed here: if Teslemetry stops accepting it (for example you revoke it), sign in again with a new one (**Configure → Sign in to Tesla Fleet or Teslemetry**). The sign-in uses your account's Teslemetry region.
2. **The energy site** with this gateway is picked automatically. You only choose when the wizard can't tell.
3. **Confirm at the Powerwall.** The wizard creates an RSA-4096 key in `config/tesla_tedapi/` and registers it with your Powerwall. Within about **10 minutes**:
   - **Powerwall 3:** switch the **On/Off switch** (left side) **OFF for about 15 seconds, then back ON**. A quick flick is ignored. Don't leave it off until the unit powers down.
   - **Other models:** switching the Powerwall's AC breaker off for about 15 seconds is reported to work on some units.

   The wizard checks every 10 seconds and continues by itself once the Powerwall confirms. It shows the start of the key's fingerprint so you can tell keys apart. If the 10-minute window closes, it registers the key again once by itself; after that it asks you to try again.

4. **Keep the sign-in, or not.** Keep it as the [cloud backup](cloud-backup.md) (a Tesla account in `config/tesla_tedapi/.pypowerwall.auth`, a Fleet API sign-in in the integration's entry), or remove it: [local only](configuration.md#local-only).

<details>
<summary>Screenshots: Tesla sign-in, confirmation, keeping the sign-in, done</summary>

<img src="images/setup-05a-sign-in-choice.png" alt="Choose how to sign in: Tesla account, Tesla Fleet or Teslemetry" width="640">

<img src="images/setup-05-tesla-sign-in.png" alt="Tesla sign-in step" width="640">

<img src="images/setup-06-confirm-key.png" alt="Waiting for the switch toggle at the Powerwall" width="640">

<img src="images/setup-06a-keep-sign-in.png" alt="Keep the Tesla sign-in as a cloud backup, or local only" width="640">

<img src="images/setup-07-done.png" alt="Setup complete" width="640">

</details>

### Tesla Fleet: your own developer app

Tesla Fleet signs in with your own Tesla developer app. The app you use for Home Assistant's [Tesla Fleet](https://www.home-assistant.io/integrations/tesla_fleet) integration works too; the two sign-ins are separate. If the app isn't added yet, Home Assistant opens its **Add application credentials** dialog for the app's **Client ID** and **Client Secret** (kept under **Settings → Application credentials**). Then Tesla's sign-in page opens: allow the energy permissions. If a blank page is left behind after the sign-in, close it: your original tab shows the result.

The app needs the energy scopes, `https://my.home-assistant.io/redirect/oauth` as a redirect URI, and a registered domain. Making one is described [below](#registering-with-the-fleet-api-developers).

On an existing setup, use **Configure → Register a new signed key**, or **Configure → Sign in to Tesla Fleet or Teslemetry** for the cloud backup only.

### B. Upload a key that is already registered

If you registered a key with `python -m pypowerwall register`, upload its `tedapi_rsa_private.pem`. It is checked (it must be an RSA private key) and copied into `config/tesla_tedapi/` with owner-only permissions. A different key already there is kept: the upload gets a file of its own. You can also link a Tesla account here for the cloud backup.

<details>
<summary>Screenshot: key upload</summary>

<img src="images/setup-08-key-upload.png" alt="Upload an existing key" width="640">

</details>

### C. Wi-Fi password only

Home Assistant must be connected to the Powerwall's `TeslaPW_…` Wi-Fi network (address `192.168.91.1`), usually through a second Wi-Fi adapter. The gateway refuses the password on its home-network address, so this only works over its Wi-Fi. A signed connection (paths A and B) works on the home network. You get local readings. To change settings, link a Tesla account (or use Tesla Fleet / Teslemetry) as a [cloud backup](cloud-backup.md). Battery dispatch, max backup and going off-grid aren't available.

You can switch to signed later: **⋮ → Reconfigure** and give the file of a key that is already registered ([path B](#b-upload-a-key-that-is-already-registered)).

<details>
<summary>Screenshot: Wi-Fi password only</summary>

<img src="images/setup-09-wifi-only.png" alt="Wi-Fi password only" width="640">

</details>

### D. Cloud only (no local connection)

For a Powerwall that Home Assistant can't reach on the network. On the first page of the wizard choose **Cloud only**, sign in (Tesla account, Teslemetry or Tesla Fleet) and pick the site. No gateway address, password or key is needed.

| Works | Needs a local connection |
|---|---|
| Solar, battery, grid and home power, battery level, energy remaining, full capacity, grid status | Lifetime and daily energy (kWh), energy flows, alerts, battery packs, temperatures, fans, phases |
| Operation mode, backup reserve, grid charging, grid export, Storm Watch | Battery dispatch, max backup, going off-grid, site limits |
| Tesla tariff, Wall Connectors | Grid outage history, firmware tracking |

- Readings are read every minute with Teslemetry or Tesla Fleet, and every 5 minutes with a Tesla account, which Tesla rate-limits (the attribute `last_updated` says when); settings every 5 minutes. For kWh in the Energy dashboard, put Home Assistant's **Integral** helper on the power sensors; at these rates it's an estimate.
- **Battery energy remaining** and **Battery full capacity** are made once Tesla reports the figures. For some sites it never does.
- **⋮ → Reconfigure** adds a local connection later: enter the gateway address and password. The entry, its entities and their history stay. A signed connection needs the file of a key that is already registered ([path B](#b-upload-a-key-that-is-already-registered)); to register one with the wizard, remove the entry and add it again with path A.
- The other way round, an entry with a cloud backup can stop using its local connection: **⋮ → Reconfigure → Use Tesla's cloud only**. The address, password and key stay saved. Not while an off-grid run started here is on.
- If Tesla's cloud doesn't answer, the entities go *unavailable* until it does.

<details>
<summary>Screenshots: cloud only</summary>

<img src="images/setup-14-cloud-only.png" alt="Cloud only: choose how to sign in" width="640">

<img src="images/setup-15-reconfigure.png" alt="Reconfigure: the connection, with the two new choices at the end" width="640">

</details>

## Signing in to Tesla

The **Sign in to Tesla** step takes either a **refresh token** or a **callback address** from a browser sign-in. The same step is used in setup, in **Configure → Link a Tesla account**, and in the *Sign in to Tesla again* repair.

### Refresh token (easiest)

No developer tools needed, and it can be pasted from a phone. Like the [Tesla Custom](https://github.com/alandtse/tesla) integration, this integration takes a **refresh token** from an app that runs Tesla's own sign-in page:

| App | Platforms |
|---|---|
| **Auth app for Tesla** | iOS, macOS (App Store) and Android |
| **Tesla Tokens** | Android (Google Play) |
| [**tesla_auth**](https://github.com/adriankumpf/tesla_auth) | Windows, macOS, Linux (command line, opens a sign-in window) |

1. Open the app and sign in to Tesla with your email, password and MFA. The sign-in happens on Tesla's page; the app only receives the tokens.
2. The app shows an **access token** and a **refresh token**. Copy the **refresh token**: a long string, usually starting with `eyJ`. The access token expires after 8 hours, so it won't do.
3. Paste it into the **Sign in to Tesla** step.

The integration swaps the token for a fresh pair straight away and keeps refreshing it.

> [!IMPORTANT]
> - **Make a new token for this integration.** Each refresh replaces the token. If two integrations share one, the one that refreshes second is signed out. Don't reuse the token from Tesla Custom, Tesla Fleet or another app.
> - **Treat it like a password.** A refresh token gives full access to your Tesla account until you change your password. Only get it from an app you trust; changing your Tesla password revokes it.

### Browser sign-in

The wizard shows a sign-in link. Tesla's sign-in ends by sending the browser to a `tesla://auth/callback?code=…` address that browsers can't open, so you copy it by hand:

1. On a computer, open the browser's developer tools (F12) on the **Network** tab.
2. Open the link and sign in, including MFA. Tesla always shows its full sign-in form.
3. In the Network list, find the request that starts with `callback?code=`, or the last redirect's `Location` header. Copy the full address.
4. Paste it into the wizard.

Codes expire within minutes and work only once. If Tesla rejects a code, the wizard shows a new link: sign in with that one and copy the address straight away. A paste that isn't from the current link leaves the link unchanged, so a sign-in tab you still have open keeps working.

## Registering with the Fleet API (developers)

You only need this for your **own** Tesla developer app: for the [Tesla Fleet sign-in](#tesla-fleet-your-own-developer-app), or to register a key with `pypowerwall register`. The Fleet API needs a developer app whose public key is hosted on a domain you own. If you already use Home Assistant's [Tesla Fleet](https://www.home-assistant.io/integrations/tesla_fleet) integration, you have both and can reuse the same developer app.

1. **Developer app.** At [developer.tesla.com/request](https://developer.tesla.com/request), create an app with:
   - OAuth grant type: *Authorization Code and Machine-to-Machine*.
   - Allowed origin: your domain, for example `https://yourdomain.com/`.
   - Allowed redirect URIs: `https://my.home-assistant.io/redirect/oauth` (for the Tesla Fleet sign-in), and one for `pypowerwall register`, for example `https://yourdomain.com/callback`. That page doesn't need to exist; you only copy its address.
   - Scopes: **Energy Product Information** and **Energy Product Settings**. The energy APIs are free; no billing is needed.

   Note the **Client ID** and **Client Secret** under *View Details → Credentials & APIs*.
2. **Host the public key** at `https://yourdomain.com/.well-known/appspecific/com.tesla.3p.public-key.pem`, with a valid certificate. Options listed in the Tesla Fleet documentation:
   - The [NGINX Home Assistant SSL proxy](https://github.com/home-assistant/addons/blob/master/nginx_proxy/DOCS.md) app, with a custom `location` for the `.well-known` path.
   - A hosting service such as [FleetKey.net](https://fleetkey.net) or [MyTeslamate](https://app.myteslamate.com/fleet).

   Tesla may silently reject some domains (for example `ddns.net` hostnames). China isn't supported. Tesla only answers an app whose domain is registered with it (the partner registration). Home Assistant's Tesla Fleet integration does this in its setup; this integration doesn't. Without it, see [Tesla's Fleet API guide](https://developer.tesla.com/docs/fleet-api/getting-started/what-is-fleet-api).
3. **Register the Powerwall key** on a computer with Python:

   ```bash
   pip install pypowerwall
   export TESLA_CLIENT_ID="your-client-id"
   export TESLA_CLIENT_SECRET="your-client-secret"
   export TESLA_REDIRECT_URI="https://yourdomain.com/callback"
   # optional, otherwise it asks: NA, EU or CN region
   export TESLA_FLEET_API_BASE="https://fleet-api.prd.na.vn.cloud.tesla.com"
   python -m pypowerwall register      # choose [2] Fleet API
   ```

   Sign in, allow the energy scopes, then paste the address the browser ends on. This sign-in is separate from the Tesla Fleet integration's, so it doesn't sign that integration out.
4. **Confirm at the Powerwall** within about 10 minutes, as in path A. The command waits until the key is `VERIFIED`.
5. **Upload** the `tedapi_rsa_private.pem` it wrote, with path B. This is the Powerwall key, not the Fleet app's key.

## Several Powerwalls

Add the integration once per **gateway**. Expansion packs and the batteries behind one gateway belong to that gateway's entry and show up by themselves.

**Several Powerwall 3s on one gateway, signed connection:** the follower Powerwalls have no address of their own; they're reached through the leader. Over the home network the signed connection reaches the leader only, so the followers' battery packs, temperatures and fans are read over the **Wi-Fi fallback address** (`192.168.91.1`, **⋮ → Reconfigure**). That needs Home Assistant to reach the Powerwall's own Wi-Fi, for example with a USB Wi-Fi adapter. Without it, totals such as power, energy, **Battery full capacity** and **Battery health** still count every Powerwall, but the followers' packs are missing and a repair says so; each follower's ***Pack* readings** sensor then reads *Not read*. If the signed connection itself uses `192.168.91.1`, the followers are read over it and no fallback address is needed. The Wi-Fi password connection reads every Powerwall.

- The second entry's entity IDs end in `_2` (both devices are called *Powerwall TEDAPI*). Rename the device to tell them apart.
- Actions need `config_entry_id` when more than one Powerwall is set up. In the action editor, pick the Powerwall from the list.
- Each entry keeps its own energy site for the cloud backup, so several Powerwalls on one Tesla account work.

### One device per Powerwall

By default everything is on one device per gateway. With **Configure → Settings → One device per Powerwall**, each Powerwall and Expansion Pack gets a device of its own, linked to the gateway's, with its battery pack sensors, fans, solar inputs and inverter temperatures. Totals, settings and everything else stay on the gateway's device.

<img src="images/setup-13-unit-device.png" alt="A Powerwall's own device, connected via the gateway's" width="640">

- Entity IDs, history and statistics don't change. On the units' devices the names are shorter, because the device name says which unit it is: *Powerwall 3 (2) Fan A speed* rather than *Powerwall TEDAPI Fan 2A speed*. Set up with the option on, new entities get IDs from the unit's name, such as `sensor.powerwall_3_battery_health`.
- Use entity IDs in automations. Device triggers, device conditions and device cards that use a unit's device stop working when the option is turned off: the units' devices are removed then, and their entities go back to the gateway's device. Turned on again, the same devices come back, with the names and areas you gave them.
- A follower Powerwall 3 that isn't read yet has its device from the start, with a **Readings** sensor that says *Not read*; what is read of it later goes onto that device. Only a unit the gateway's configuration doesn't list starts on the gateway's device and moves when its pack is read.

## Next steps

- [Configuration](configuration.md): polling interval, alert options, dispatch limits, cloud backup.
- [Energy dashboard](energy-dashboard.md).
- [Dashboards](dashboards.md).
