# Safety

**Disclaimer.** This integration is provided "as is", without warranty of any kind, under the MIT license. It controls electrical equipment through interfaces Tesla doesn't document, and nobody knows every way that could go wrong. You are responsible for how you use it: for staying within what your installation can safely carry, your network operator's rules (including export limits) and your Powerwall warranty. The author is not liable for any damage, loss, cost or penalty that results.

This integration controls real electrical equipment through interfaces Tesla doesn't document. Monitoring is harmless. Changing settings is what the Tesla app does too. **Battery dispatch and going off-grid go further.** Read this page before you use them.

> [!WARNING]
> **Not affiliated with Tesla.** Tesla can change these interfaces at any time, and a firmware update may change how commands behave. You use the control features at your own risk.

## Battery dispatch

Applies to `dispatch_battery_power`, `freeze_battery`, `charge_to` and `discharge_to`.

- **A dispatch ignores your grid export setting, and the Powerwall ignores the backup reserve during one.** On a Powerwall 3, a discharge exported to the grid with export set to *never*. The site import and export limits your installer set still apply (reported on Powerwall 3, firmware 26.34.3). The integration stops a discharge at the backup reserve unless you pass `min_soc` (option **Discharges stop at the backup reserve**), refuses such a discharge while the reserve hasn't been read, and refuses calls above **Largest dispatch power**.
- **Dispatching may affect your warranty.** Tesla's warranty may cover unlimited cycles only for self-consumption, time-based control and backup, and limit other use to a total energy throughput (37.8 MWh is quoted for some units). Dispatching may count as other use. Check your own warranty.
- **A charge uses the grid only while Grid charging is on.** Turn it on before a dispatch that should charge from the grid, or turn on the option **Turn on grid charging for a charge** to have each charge turn it on and off again; it may cost money on your tariff.
- **If Home Assistant stops, the dispatch stops.** When it stops or restarts normally, the battery is handed back straight away. If it crashes, hangs or loses power, the Powerwall returns to normal within 2 minutes: commands are sent in steps of at most 2 minutes.
- **If the battery level can't be read, the dispatch stops.** Its limits are checked against the battery level, so a charge or discharge isn't started or renewed once the level is 2 minutes old (the **Battery level may be this old** option, 1–5 minutes; or 2½ polling intervals, if longer) and one extra read of it doesn't bring a fresh one: a new one is refused with an error, also when a planner re-sends it, and a running one ends when its last command has run out, 2 minutes later (event reason `battery_level_unknown`). A 0 W hold is still allowed, since it moves no energy; a freeze holds the battery (0 W) until a fresh reading arrives.
- **Your retailer or VPP may also control the Powerwall.** They can change modes or grid charging from the cloud, and their changes can fight yours.
- **Limits use the Tesla app scale** (**Battery level**).

Good practice:

- Set **Largest dispatch power** to what your installation can safely carry (below).
- Give every dispatch a time limit and a battery level limit. The **Freeze battery** buttons use the action's defaults for up to 24 hours: end them with **Stop battery dispatch**.
- Consider Tesla's own **Time-Based Control** with the [Tesla tariff](tesla-tariff.md) instead: no dispatch at all.

**Choosing Largest dispatch power.** It goes up to 30,000 W and defaults to 10,000 W, which is what one Powerwall 3 accepts. Only raise it to what your whole installation can safely carry. Check with your installer if you're not sure:
- **Powerwalls:** how many units you have and what each one can deliver. Expansion packs add energy, not power.
- **Wiring and protection:** the cables, breakers and the circuits between the Powerwalls and the switchboard.
- **Gateway and backup switch:** their current ratings.
- **Grid connection:** your supply rating and any export limit from your network operator (for example 5 kW per phase), including how it splits across phases.

The Powerwall refuses what it can't deliver, but it doesn't know your wiring or your network operator's rules. A dispatch ignores the grid export setting, but the site import and export limits your installer set still apply: on four Powerwall 3s with a Backup Gateway 2 (firmware 26.34.3), grid export stayed at a 2 kW export limit and grid import at a 5 kW import limit during dispatches asking for 7 kW (thanks [@acbcarneiro](https://github.com/acbcarneiro)). Watch your grid power the first time anyway: that is one site, and not every installation has a limit set.

## Going off-grid

`go_off_grid` opens the Powerwall's grid contactor, exactly like *Go off-grid* in the Tesla app.

- **If the battery runs out before the house is reconnected, your power goes off.** Always set `min_soc` or `duration_minutes` high enough.
- **The automatic reconnect needs Home Assistant running.** If Home Assistant (or the host, or the network) is down when the time is up, nothing reconnects; the Powerwall stays off-grid until you reconnect it here or in the Tesla app.
- Solar stops for about 30 seconds while the contactor switches.
- Don't use it for long periods unattended. It's meant for testing your backup, with you nearby.
- **Going off-grid to limit solar** (`curtailment: true`, or the last resort in the negative feed-in blueprint) switches the grid contactor each time it runs. That wears the contactor, and Tesla's warranty may not cover it. Use it only where Grid export *never* doesn't stop the export. Such runs reconnect at 40 % (or the backup reserve), after 6 hours a day by default, and at midnight.

The integration helps:

- It refuses unless the Powerwall is on the grid and the battery is above the reconnect level (default: the backup reserve; without `min_soc` it also refuses while the reserve hasn't been read). The battery level must be recent (one extra read is tried).
- While off-grid, if the battery level hasn't been read for 10 minutes (or 3 polling intervals, if longer), the reconnect level can't be checked: it reconnects (`reason: no_reading`) rather than let the house drain the battery unseen.
- `confirm: true` is required for the action.
- The **Go off-grid** button is disabled by default, because one press does it, without a confirmation. It reconnects after 60 minutes, or sooner at 30 % battery (the backup reserve, if higher), and is refused at or below that level.
- If the gateway refuses the command, or doesn't report the switch within 90 seconds, it sends a reconnect and fails, so the contactor can't open later on. If that reconnect fails too, the request is watched like a run (it reconnects at its end time or reconnect level) until the gateway shows the grid stayed on.
- The run is saved before the command is sent, so the reconnect still happens after a restart, even one while the contactor moves, and the switch isn't counted as a grid outage. A failed reconnect is retried every minute, with a repair.

## Max backup

`start_max_backup` charges the battery to full, from the grid if needed, and holds it. It's the same command Storm Watch uses. Grid charging during a max backup may cost money on your tariff. The **Start max backup** button starts one of 24 hours with one press; **Cancel max backup** ends it.

## Postponing a calibration

`delay_battery_calibration` (also the **Delay battery calibration** button and the **Postpone** button of the Calibration alert blueprint) can't be undone. The gateway allows only a limited number of postponements, and a call may use one even when no calibration is waiting; not every firmware says how many are left. Use it only while **Battery calibrating** is on.

## Site limits

The **Site import limit** and **Site export limit** numbers send a new value at once, without the `confirm` that [`set_site_limit`](actions.md#tesla_tedapiset_site_limit) asks for. They're disabled by default: read the action's caution before you enable them.

## MQTT commands

[MQTT commands](mqtt.md#commands) are off by default. With them on, anyone who can publish to your MQTT broker can change settings, and with battery control on also dispatch the battery, within the same limits as the actions here. Restrict publishing to `<base>/cmd/#` with the broker's access rules, and set a command secret: commands must then be [signed](mqtt.md#signed-commands) with it, and battery control commands need one.

## The key and your Tesla sign-in

- The RSA private key and the Tesla sign-in are stored in `config/tesla_tedapi/` with owner-only permissions. **Anyone with the key and access to your network can control the Powerwall.** Treat both like passwords.
- They're included in Home Assistant backups. Keep your backups private.
- The key this integration uses can't be removed from here: remove it in the Tesla app if you stop using it. Other registered keys can be removed with [`remove_registered_key`](actions.md#tesla_tedapiremove_registered_key).
- See [SECURITY.md](../SECURITY.md) for reporting vulnerabilities and what to do if a secret leaks.

## Experimental features

The **On-grid solar curtailment (experimental)** switch writes a flag in the gateway's configuration whose exact effect isn't known. It has not been tested on a real Powerwall. It's disabled by default; enable it only to experiment, and watch your solar output.
