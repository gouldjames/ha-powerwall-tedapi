# How it works and limitations

- [Architecture](#architecture)
- [Data updates](#data-updates)
- [What is stored](#what-is-stored)
- [Privacy and security](#privacy-and-security)
- [Known limitations](#known-limitations)
- [Quality](#quality)

## Architecture

```text
                 home network                                 internet (optional)
┌────────────────┐   signed TEDAPI (v1r)    ┌──────────────┐
│ Home Assistant │ ───────────────────────▶ │   Powerwall  │
│  tesla_tedapi  │   readings + commands    │   gateway    │
│  (aiopytedapi) │ ─ ─ Wi-Fi fallback ─ ─ ▶ │ 192.168.91.1 │
│                │                          │              │
└───────┬────────┘                          └──────────────┘
        │  only when local can't answer,
        │  and for cloud-only features
        ▼
┌──────────────────────────────────┐
│ Cloud backup                     │
│  • Owner API (Tesla account)     │
│  • Fleet API (Tesla Fleet or     │
│    Teslemetry)                   │
└──────────────────────────────────┘
```

- **Readings** come from the gateway on your network. With the **Cloud readings while the gateway is unreachable** option, power, battery level, battery energy and the grid status come from the cloud backup while the gateway can't be reached.
- **Wall Connectors** come from the cloud backup.
- **One library talks to the gateway:** [aiopytedapi](https://pypi.org/project/aiopytedapi/), on Home Assistant's own connection pool. It also does the Tesla account sign-in and the Owner API calls.
- **Settings** are written to the gateway over the signed connection. The [cloud backup](cloud-backup.md) is only used when that fails, or on a Wi-Fi password connection.
- **Dispatch, max backup and go off-grid** are local only.
- **Storm Watch, grid services, the off-grid vehicle charging reserve and the tariff** exist only in Tesla's cloud, so they always use the cloud backup.
- The **signed connection** uses an RSA key registered once with your Powerwall. Each command is signed with it; the gateway also needs the password from the QR sticker, unless the connection is set up [without the customer login](setup.md#which-password).
- **Cloud only** has no local connection at all: readings and settings both go through the cloud backup, and everything that is local only is missing. See [Setup](setup.md#d-cloud-only-no-local-connection).

## Data updates

The integration polls the gateway every 30 seconds by default (**Polling interval**, 10–300 s). Each poll reads power flows, battery level, grid status, settings, energy counters, battery packs, temperatures, fans, phases and alerts in one go. With **Fast polling interval for power**, power, battery level and grid status are also read in between. Some values are read on their own schedule:

| What | How often |
|---|---|
| Backup events (signed connection) | Every 5 minutes, straight after a max backup is started or cancelled, and at the next poll after the cloud's **Storm Watch active** changes |
| Network status, registered keys and calibration delay status | Every 5 minutes, and straight after an action changes them |
| Settings from the cloud backup, when the gateway can't give them | Cached for 5 minutes |
| Storm Watch, grid services, off-grid vehicle charging reserve | Every 30 minutes |
| Power, battery level and grid status, with **Fast polling interval for power** set | Every 5–60 s (your setting); everything else stays at the polling interval |
| Wall Connectors, and cloud readings while the gateway is unreachable (both from the cloud backup, only when needed) | Every minute through Tesla Fleet or Teslemetry, every 5 minutes through the Owner API |
| Tesla tariff (option) | Every 6 hours, and after each write |
| Cloud backup health check | About once an hour, or 10 minutes after a failure |
| Restoring a dropped setting | At most every 2 minutes per setting |

After you change a setting, the integration reads the Powerwall again straight away, so the entity shows the new value within seconds. A change made through the cloud is read back for up to 5 minutes.

If the gateway can't be reached, readings show *unavailable* until it answers again (or, with the **Cloud readings** option, power, battery level, battery energy and the grid status come from the cloud backup). Nothing is filled in for the missed time, except that the lifetime energy counters catch up and the [energy flows](entities.md#energy-flows) fill gaps of up to 24 hours from them. A single fast poll the gateway doesn't answer keeps the last readings; the next miss shows them as unavailable.

**Choosing a polling interval:** 30 s suits most people. Shorter intervals give smoother power graphs and quicker dispatch limits, but more load on the gateway and a bigger database. If you also run Powerwall-Dashboard or another poller, consider a longer interval. For smooth power graphs, set **Fast polling interval for power** (5–60 s) and keep the polling interval for everything else.

## What is stored

| Where | What |
|---|---|
| Config entry | Gateway address and password, key path, connection type, Tesla account email and site (if linked), options. |
| `config/tesla_tedapi/` | `tedapi_rsa_private.pem` (the key), `tedapi_rsa_public.der`, `.pypowerwall.auth` (Owner API tokens), `.pypowerwall.site` (the energy site). Owner-only permissions. A key registered or uploaded later is kept beside it as `tedapi_rsa_private_<start of its fingerprint>.pem`: a key file is never written over. The entry's **RSA private key file** (under **Reconfigure**) says which one is in use. |
| `.storage/tesla_tedapi.<entry>` | Alert start times, the settings to restore, whether a charge turned on grid charging, outage history, firmware history, today's energy baselines, grid counter check, energy flow totals, battery capacity samples. Removed when you delete the entry. |
| `.storage/tesla_tedapi.<entry>.off_grid` | A running off-grid run, so the reconnect survives a restart, and today's off-grid time for curtailment. |
| Recorder | States, and the attributes that matter in history. Attributes that change on nearly every reading or are only detail (pack temperatures and remaining energy, the grid counter check figures, Setup health checks, fan duty, alert details) are shown live but not recorded. |

## Privacy and security

- **No data leaves your network**, except with the Tesla sign-in that registers the key and, if you keep it, the cloud backup. Both go only to Tesla (directly, or through Teslemetry). A cloud-only entry gets all its readings from Tesla.
- The key and the Tesla sign-in are secrets: anyone with the key on your network can control the Powerwall. They're included in Home Assistant backups.
- **Diagnostics downloads** hide the password, email, site ID, serial numbers, MAC addresses and the tariff's plan and retailer names. The optional gateway configuration in diagnostics also removes location (the country, grid code and time zone stay), names and credentials. Check a download before you share it.
- See [SECURITY.md](../SECURITY.md).

## Known limitations

- **Interfaces Tesla can change.** Tesla doesn't publish TEDAPI or the signed (v1r) protocol. A Powerwall firmware update can change or break them without notice.
- **Registering a key needs the Tesla cloud** once: a Tesla account, Tesla Fleet or Teslemetry sign-in, or `pypowerwall register`. The gateway doesn't confirm a key registered only over the local network.
- **The Wi-Fi password connection can't change settings locally**, and has no battery dispatch or max backup. Settings changes need a cloud backup.
- **Cloud-only settings:** Storm Watch, grid services and the off-grid vehicle charging reserve need a cloud backup.
- **A cloud-only entry** has power, battery level, grid status and settings, read every 1 to 5 minutes. It has no battery dispatch, energy counters, alerts or battery packs.
- **A signed connection without the customer login** has no energy counters: the gateway gives them only with the login.
- **Through the cloud, backup reserve stops at 80 %.** Tesla's cloud caps it. Locally any value up to 100 % works, and max backup charges to full; neither is available through the cloud.
- **Battery dispatch, max backup, going off-grid and reconnecting are local only**, with no cloud fallback.
- **The key this integration uses can't be removed from here.** Remove it in the Tesla app. Other registered keys can be removed with [`remove_registered_key`](actions.md#tesla_tedapiremove_registered_key).
- **Tested on Powerwall 3, with and without Expansion Packs.** Powerwall 2 / Powerwall+ are less tested; some readings depend on the model and firmware. See [Compatibility](compatibility.md).
- **No history backfill** for readings missed while the gateway was unreachable (battery history from Tesla Fleet / Teslemetry can be [imported](actions.md#tesla_tedapiimport_battery_history)).
- **Some changes reload the integration**, which ends a running battery dispatch: [which ones](configuration.md#settings). Other settings apply without a reload.
- **Outages are only seen while Home Assistant and your network have power.**

## Quality

[`quality_scale.yaml`](../custom_components/tesla_tedapi/quality_scale.yaml) tracks Home Assistant's [integration quality scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/) rule by rule. It is a self-assessment (the scale is only reviewed for core integrations): Bronze, Silver and Gold rules are done. Platinum needs polling, settings and commands awaited directly instead of run in worker threads, Home Assistant's own web session for every request, and strict typing.
