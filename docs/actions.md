# Actions

The integration adds these actions (formerly called *services*). Try them in **Developer tools → Actions**.

**`config_entry_id`** is optional on every action. You only need it with more than one Powerwall; the action editor then shows a list to pick from.

| Action | Needs | What it does |
|---|---|---|
| [`dispatch_battery_power`](#tesla_tedapidispatch_battery_power) | Signed | Run the battery at a fixed power for a set time. |
| [`freeze_battery`](#tesla_tedapifreeze_battery) | Signed | Run the battery one way only: charge from surplus solar, or cover the home. |
| [`charge_to` / `discharge_to`](#tesla_tedapicharge_to--tesla_tedapidischarge_to) | Signed | Charge or discharge until a battery level is reached. |
| [`resume_battery_operation`](#tesla_tedapiresume_battery_operation) | Signed | End a dispatch now. |
| [`start_max_backup`](#tesla_tedapistart_max_backup) | Signed | Charge to full and hold it for a set time. |
| [`cancel_max_backup`](#tesla_tedapicancel_max_backup) | Signed | End a max backup. |
| [`go_off_grid`](#tesla_tedapigo_off_grid) | Signed | Disconnect the house from the grid. |
| [`reconnect_grid`](#tesla_tedapireconnect_grid) | Signed | Reconnect the house to the grid. |
| [`get_tariff` / `set_tariff`](#tesla_tedapiget_tariff--tesla_tedapiset_tariff) | Cloud backup + Tesla tariff option | Read or write Tesla's tariff. |
| [`import_battery_history`](#tesla_tedapiimport_battery_history) | Two energy sensors with history | One-off copy of earlier battery history. |
| [`set_site_limit`](#tesla_tedapiset_site_limit) | Signed | Set or remove the site's grid import or export limit. |
| [`delay_battery_calibration`](#tesla_tedapidelay_battery_calibration) | Signed | Postpone the next battery calibration. |
| [`remove_registered_key`](#tesla_tedapiremove_registered_key) | Signed | Remove a key registered with the gateway. |

> [!WARNING]
> Battery dispatch and going off-grid change how your house is powered and may affect your warranty. Read [Safety](safety.md) first.

## Battery dispatch: start here

Charging or discharging on command is done with actions, not with a switch or a setting:

```yaml
action: tesla_tedapi.dispatch_battery_power
data:
  power_watts: 5000       # + discharge, - charge, 0 holds idle
  duration_seconds: 1800  # 30 minutes
```

- **To a battery level instead of for a time:** `tesla_tedapi.charge_to` / `discharge_to`.
- **One way only** (charge from surplus solar, or cover the home): `tesla_tedapi.freeze_battery`.
- **Stop early:** `tesla_tedapi.resume_battery_operation`, or the **Stop battery dispatch** button.
- **From a dashboard:** [charge and export buttons](dashboards.md#charge-and-export-buttons).
- **Settings that apply** (**Configure → Settings → Battery dispatch**): whether a discharge stops at the backup reserve, and **Largest dispatch power**.
- **How much power:** no more than **Largest dispatch power** (default 10,000 W, at most 30,000 W). Within that the Powerwall decides: it refuses what it can't deliver, and the action then fails with the gateway's reason and status code in the error. One Powerwall 3 (with or without an expansion pack) refuses more than 10,000 W. With several Powerwalls, raise **Largest dispatch power** only to what your installation can safely carry: wiring, breakers, gateway and backup switch ratings, and your grid connection and export limit ([Safety](safety.md#battery-dispatch)). Try a short dispatch first and watch your grid export.

---

## `tesla_tedapi.dispatch_battery_power`

Hold the battery at a fixed power for a set time.

| Field | Required | |
|---|---|---|
| `power_watts` | Yes | **+** discharge, **−** charge, `0` holds the battery idle. Up to ±30,000 W, and no more than **Largest dispatch power** in the options. The Powerwall refuses more than it can deliver (one Powerwall 3: 10,000 W). |
| `duration_seconds` | Yes | 1 s to 24 h. |
| `min_soc` | No | End a discharge when **Battery level** falls to this. Default: the backup reserve (option **Discharges stop at the backup reserve**); while the reserve hasn't been read, a discharge without `min_soc` is refused. |
| `max_soc` | No | End a charge when **Battery level** reaches this. |
| `config_entry_id` | No | Only with several Powerwalls. |

How a dispatch runs:

- The command is sent in steps of at most **2 minutes** and renewed every 30 seconds. When Home Assistant stops or restarts, the dispatch ends straight away (reason `unloaded`). If it crashes, hangs or loses power, the Powerwall goes back to normal within 2 minutes.
- When the time is up or a limit is reached, the battery is handed back. Limits are checked on every reading.
- A new call replaces a running dispatch.
- The call is refused if the battery is already past the limit.
- A charge draws from the grid only while **Grid charging** is on. With it off, the battery charges from solar only, and the integration logs a warning when the charge starts. With the option **Turn on grid charging for a charge** on, the charge turns it on instead, and off again when it ends.
- **Dispatch active** shows the running dispatch, and [`tesla_tedapi_dispatch_ended`](events.md#tesla_tedapi_dispatch_ended) fires when it ends.
- Some changes reload the integration, which ends a running dispatch: [which ones](configuration.md#settings). The other settings apply straight away.

```yaml
# Charge at 5 kW for 2 hours, stop at 90 %
action: tesla_tedapi.dispatch_battery_power
data:
  power_watts: -5000
  duration_seconds: 7200
  max_soc: 90
```

**Response** (optional): the dispatch as **Dispatch active** shows it (`active`, `power_watts`, `started`, `ends`, `min_soc`, `max_soc`, `target_soc`, `freeze`, `max_power_watts`), plus the gateway's `response`.

---

## `tesla_tedapi.freeze_battery`

Run the battery one way only, at the power the readings call for. Made for Predbat's freeze charging and freeze exporting ([Predbat](predbat.md)).

| `direction` | The battery | Surplus solar |
|---|---|---|
| `charge_only` | Charges from the solar the home doesn't use; never discharges. The home runs from the grid when solar isn't enough. | Charges the battery. |
| `discharge_only` | Covers what the home uses beyond solar; never charges. | Exported. |

| Field | Required | |
|---|---|---|
| `direction` | Yes | `charge_only` or `discharge_only`. |
| `duration_seconds` | Yes | 1 s to 24 h. |
| `max_power_watts` | No | The most the battery charges or discharges. Default and limit: **Largest dispatch power**. |
| `min_soc` | No | With `discharge_only`: hold the battery once **Battery level** falls to this. Default: the backup reserve (option **Discharges stop at the backup reserve**); while the reserve hasn't been read, `discharge_only` without `min_soc` is refused. |
| `max_soc` | No | With `charge_only`: hold the battery once **Battery level** reaches this. |
| `config_entry_id` | No | Only with several Powerwalls. |

It runs as a dispatch (above): the same 2-minute steps, **Dispatch active** and [`tesla_tedapi_dispatch_ended`](events.md#tesla_tedapi_dispatch_ended), and a new call (a dispatch or a freeze) replaces it. The differences:

- The power follows each reading, so when the home's use changes suddenly, the difference comes from or goes to the grid until the next reading (one polling interval).
- At `min_soc` or `max_soc`, or without a fresh local reading, the battery is held (0 W) and the freeze goes on; it doesn't end there.
- It never turns **Grid charging** on.

The **Freeze battery (charge only)** and **Freeze battery (discharge only)** [buttons](entities.md#buttons) start one with the defaults, for up to 24 hours.

```yaml
# Cover the home from the battery for an hour, never charging it
action: tesla_tedapi.freeze_battery
data:
  direction: discharge_only
  duration_seconds: 3600
```

---

## `tesla_tedapi.charge_to` / `tesla_tedapi.discharge_to`

Charge or discharge at a set power until **Battery level** reaches `target_soc`, or until `max_minutes` pass. They run as a dispatch (above) and end with reason `target_reached` or `completed`. They're refused when the battery is already at the target.

| Field | Required | |
|---|---|---|
| `target_soc` | Yes | 1–100 %. |
| `power_watts` | Yes | 100–30,000 W, **without a sign**: the action decides the direction. The same limits apply as for `dispatch_battery_power`. |
| `max_minutes` | Yes | 1–1440. |
| `config_entry_id` | No | Only with several Powerwalls. |

```yaml
# Charge to 80 % at 3 kW, for at most 2 hours
action: tesla_tedapi.charge_to
data:
  target_soc: 80
  power_watts: 3000
  max_minutes: 120
```

```yaml
# Export down to 40 % at 5 kW, for at most an hour
action: tesla_tedapi.discharge_to
data:
  target_soc: 40
  power_watts: 5000
  max_minutes: 60
```

`charge_to` charges from solar and, if **Grid charging** is on (or the option **Turn on grid charging for a charge**), from the grid. `discharge_to` overrides the export setting, so the battery may export.

---

## `tesla_tedapi.resume_battery_operation`

End a dispatch now and hand the battery back to the Powerwall's normal mode. It also clears a dispatch left over from before a restart, so it's safe to call any time. The **Stop battery dispatch** [button](entities.md#buttons) does the same.

```yaml
action: tesla_tedapi.resume_battery_operation
```

---

## `tesla_tedapi.start_max_backup`

Start a backup event, the same command Storm Watch uses: the Powerwall charges to full (from the grid if solar isn't enough) and keeps the battery full for the duration, then returns to normal. It works without Storm Watch, for example from a weather warning or before a planned outage. A new call replaces a running max backup. **Backup event** shows it.

| Field | Required | |
|---|---|---|
| `duration_minutes` | Yes | 1–2880 (48 hours). |
| `config_entry_id` | No | Only with several Powerwalls. |

The **Start max backup** [button](entities.md#buttons) starts one of 24 hours.

```yaml
# Keep the battery full for 6 hours when a severe weather warning arrives
action: tesla_tedapi.start_max_backup
data:
  duration_minutes: 360
```

This also charges to 100 %, which a backup reserve set through Tesla's cloud can't (it's capped at 80 %).

---

## `tesla_tedapi.cancel_max_backup`

End a max backup started here or in the Tesla app. Events Tesla scheduled (Storm Watch) aren't affected; turn the **Storm Watch** switch off to stop those. The **Cancel max backup** [button](entities.md#buttons) does the same.

```yaml
action: tesla_tedapi.cancel_max_backup
```

---

## `tesla_tedapi.go_off_grid`

> [!CAUTION]
> **This disconnects your house from the grid.** If the battery runs out before the house is reconnected, your power goes off.

The same command as *Go off-grid* in the Tesla app: the Powerwall opens its grid contactor and the house runs on battery and solar. Solar stops for about 30 seconds while the contactor switches.

| Field | Required | |
|---|---|---|
| `confirm` | Yes | Must be `true`. |
| `duration_minutes` | No | 1–1440 (24 hours). Reconnect after this long. |
| `min_soc` | No | Reconnect when **Battery level** falls to this. Default: the backup reserve; while the reserve hasn't been read, a run without `min_soc` is refused. |
| `curtailment` | No | `true`: a last-resort way to limit solar on the Powerwall's own inputs, which off-grid only produce what the house and battery take. Such a run reconnects at 40 % (or the backup reserve, if higher) unless `min_soc` is given, at midnight, and once the daily limit is used up. Try Grid export *never* first; see [Safety](safety.md#going-off-grid). |
| `daily_limit_minutes` | No | With `curtailment`: off-grid time for curtailment allowed per day, 1–1440. Default 360 (6 hours). |
| `config_entry_id` | No | Only with several Powerwalls. |

How an off-grid run works:

- It's refused unless the Powerwall is on the grid and the battery is above `min_soc`.
- It then waits up to 90 seconds for the gateway to report the grid as down. If that doesn't happen, it takes the request back (sends a reconnect) and fails, so the contactor can't open later on.
- The integration reconnects when the time is up or the battery falls to `min_soc`. The run is saved, so this also works after a restart.
- **If Home Assistant isn't running, nothing reconnects:** the Powerwall stays off-grid until you reconnect it here or in the Tesla app.
- If an automatic reconnect fails, it's tried again every minute and a repair says so.
- **Grid connected** turns off and its attributes show the run. [`tesla_tedapi_off_grid_ended`](events.md#tesla_tedapi_off_grid_ended) fires when it ends.

```yaml
# Test the backup for 15 minutes, back on the grid early if the battery falls to 50 %
action: tesla_tedapi.go_off_grid
data:
  confirm: true
  duration_minutes: 15
  min_soc: 50
```

**Response** (optional): `off_grid_run`, `off_grid_since`, `reconnect_at`, `reconnect_below`, `curtailment`, `grid_status`, and the gateway's `response`.

The **Go off-grid** [button](entities.md#buttons) (disabled by default) starts a 60-minute run that reconnects at 30 % battery, or at the backup reserve if that's higher.

---

## `tesla_tedapi.reconnect_grid`

Reconnect the house to the grid, also after *Go off-grid* in the Tesla app. It waits up to 90 seconds for the Powerwall to start syncing to the grid (**Grid connected** turns back on once it has synced). It fails during a real outage, when there's no grid to sync to. The **Reconnect to the grid** [button](entities.md#buttons) does the same.

| Field | Required | |
|---|---|---|
| `curtailment_only` | No | `true`: reconnect only if the house went off-grid here with `curtailment`; otherwise do nothing. For automations that shouldn't end an off-grid run they didn't start. |
| `config_entry_id` | No | Only with several Powerwalls. |

```yaml
action: tesla_tedapi.reconnect_grid
```

**Response** (optional): `grid_status` and the gateway's `response`; `reconnected: false` when `curtailment_only` left it alone.

---

## `tesla_tedapi.get_tariff` / `tesla_tedapi.set_tariff`

Read or write the tariff Tesla uses for Time-Based Control. They need a [cloud backup](cloud-backup.md) and the **Tesla tariff (cloud)** option. See **[Tesla tariff](tesla-tariff.md)** for the format, examples and the read-back.

**`get_tariff`** always returns a response: `backend` (which backup answered) and `tariff` (Tesla's raw tariff).

```yaml
action: tesla_tedapi.get_tariff
response_variable: tariff
```

**`set_tariff`** fields:

| Field | Default | |
|---|---|---|
| `tou_settings` | (required) | Tesla's write format: an object with `tariff_content_v2` only. |
| `dry_run` | `true` | Only check, list what Tesla would change (`warnings`) and show what would be sent. |
| `read_back` | `full` | `full`: read back for up to 25 s. `once`: one read after 15 s, for scheduled writes. `none`: no read; the next tariff read confirms it. |
| `only_if_changed` | `false` | Skip the write when these are the rates last sent, or the ones Tesla shows. |

For a complete `set_tariff` example (a check with `dry_run`, then the write), see [Writing a tariff](tesla-tariff.md#writing-set_tariff).

---

## `tesla_tedapi.import_battery_history`

A one-off copy of the battery charged and discharged history of two energy sensors you pick (for example **Tesla Fleet**'s or **Teslemetry**'s *Battery charged* and *Battery discharged*) into this integration's **Battery energy charged** and **Battery energy discharged** statistics, for the time before this integration's own history starts. The imported hours join the existing statistics without a jump, so the Energy dashboard shows one continuous battery history.

> [!IMPORTANT]
> Take a Home Assistant backup first: an import is hard to undo. Run it with `dry_run: true` (the default) and check the result before you run it for real.

| Field | Default | |
|---|---|---|
| `dry_run` | `true` | Only show what would be imported. |
| `source_charged` | (required) | The energy sensor to copy charged energy from. |
| `source_discharged` | (required) | The energy sensor to copy discharged energy from. |
| `net` | `false` | Copy into **Battery energy charged (net)** and **Battery energy discharged (net)** instead, for example after switching the Energy dashboard to them. |
| `config_entry_id` | | Only with several Powerwalls. |

The response's `summary` lists, per sensor, the `source`, the number of `hours`, the `kwh`, the period (`from`, `to`) and where it joins (`join`).

```yaml
# Check first (dry_run is the default); run again with dry_run: false to import
action: tesla_tedapi.import_battery_history
data:
  source_charged: sensor.my_powerwall_battery_charged        # your sensors
  source_discharged: sensor.my_powerwall_battery_discharged
  dry_run: true
response_variable: result
```

It's refused when there is nothing to import, when the history was already imported, or when the two *(net)* sensors don't exist (a signed connection without the customer login, or cloud only).

See [Migrating](migration.md) for keeping the rest of your Energy dashboard history.

---

## `tesla_tedapi.set_site_limit`

> [!CAUTION]
> An installer may have set an import or export limit to meet your grid connection agreement (for example a network export limit). Don't raise or remove one unless you're allowed to. You change it at your own risk; check your agreement and your warranty first.

Sets the limit the Powerwall keeps the whole site to (grid import or export, in kW), or removes it. Battery dispatches keep to these limits too. The **Site import limit** and **Site export limit** [sensors](entities.md#network-site-limits-and-keys) show the result; number entities of the same names (disabled by default) set a limit without an action call. Returns the new limits (`import_limit_kw`, `export_limit_kw`; `null` for no limit).

| Field | Required | |
|---|---|---|
| `direction` | Yes | `import` or `export`. |
| `limit_kw` | No | The limit in kW. `0` allows no import (or export) at all. Leave it out to remove the limit. |
| `confirm` | Yes | Must be `true`. |
| `config_entry_id` | No | Only with several Powerwalls. |

```yaml
action: tesla_tedapi.set_site_limit
data:
  direction: export
  limit_kw: 5
  confirm: true
```

Remove the import limit (leave `limit_kw` out):

```yaml
action: tesla_tedapi.set_site_limit
data:
  direction: import
  confirm: true
response_variable: limits
```

---

## `tesla_tedapi.delay_battery_calibration`

> [!CAUTION]
> This can't be undone. The gateway allows only a limited number of delays, and a call may use one even when no calibration is waiting. Not every firmware says how many are left. Call it only while **Battery calibrating** is on.

Postpones the Powerwall's next battery calibration by `delay_hours` (1–168; the Tesla app offers 1 to 3 days on a Powerwall 3, and on a Powerwall 2 only 1 day for a calibration already running). A calibration can't be started this way, only postponed. See [Battery calibration](alerts.md#battery-calibration) for what a calibration does.

- Returns the calibration delay status where the firmware reports it (also the **Calibration delays left** sensor).
- The **Delay battery calibration** [button](entities.md#buttons) does the same for 24 hours.
- Firmware that doesn't support the delay makes the action say so.
- A Powerwall 3 on 26.34.3 accepts the delay but reports no status. That was tried with no calibration waiting, so whether a calibration then moves isn't confirmed.

| Field | Required | |
|---|---|---|
| `delay_hours` | Yes | 1–168. |
| `config_entry_id` | No | Only with several Powerwalls. |

```yaml
action: tesla_tedapi.delay_battery_calibration
data:
  delay_hours: 24
response_variable: calibration
```

---

## `tesla_tedapi.remove_registered_key`

Removes a key registered with the gateway: that app, vehicle or client can no longer send it commands, and adding it back needs a new registration through Tesla. Use it for keys that never verified (state `pending_verification_timeout` in the **Registered keys** sensor). The key this integration uses is refused. Returns the registered keys after the removal, as the sensor's attributes list them.

| Field | Required | |
|---|---|---|
| `fingerprint` | Yes | The start of the key's fingerprint (8 or more characters), from the `keys` attribute of **Registered keys**. It must match exactly one key. |
| `confirm` | Yes | Must be `true`. |
| `config_entry_id` | No | Only with several Powerwalls. |

**Listing the keys:** there's no action for it: the **Registered keys** sensor reads them every 5 minutes. In **Developer tools → Template**:

```jinja
{% for key in state_attr('sensor.powerwall_tedapi_registered_keys', 'keys') %}
{{ key.fingerprint }}  {{ key.type }}  {{ key.state }}{{ '  (this integration)' if key.this_key }}
{% endfor %}
```

**Removing one:**

```yaml
action: tesla_tedapi.remove_registered_key
data:
  fingerprint: 0123456789abcdef    # from the list above
  confirm: true
response_variable: keys
```

**Adding a key:** there's no action: a key is registered through Tesla's cloud and confirmed at the Powerwall. Use **Configure → Register a new signed key** (see [Configuration](configuration.md#options-configure)).
