# Changelog

## 2.9.2

- **A fork** of [cnapagoda/ha-powerwall-tedapi](https://github.com/cnapagoda/ha-powerwall-tedapi) with the fixes below. The integration's documentation and issue links, the README, SECURITY.md, the issue forms and the install steps point to the fork; it's installed from HACS as a custom repository.
- **Breaking, security:** MQTT commands with a **Command secret** are signed with it instead of carrying it: `{"ts", "body", "sig"}`, where `sig` is the HMAC-SHA256 of the topic, time and fields. The `token` field of earlier versions, which anything that could read the command topics saw and could send again, is refused (`signature_required`), with a warning in the log the first time. A command more than 60 seconds old or from before the integration started (`expired`), or one already used (`replayed`), isn't run. [MQTT](docs/mqtt.md#signed-commands) has command line, Python and Node-RED examples. Battery control commands need a secret: without one, anything that could publish to the broker could drain or charge the battery. With battery control on and no secret (set up with an earlier version), they are refused with `secret_required` and a repair says so. Setting commands without a secret are unchanged. The options no longer save battery control on without a secret.
- **Security:** a gateway seen at a new address (DHCP discovery) is followed there only if it presents the same TLS certificate as at its old address. Before, a device that copied the gateway's MAC address and announced a `teslapw` hostname was followed, and the next poll sent it the gateway password. The certificate is recorded each time the integration loads and reads the gateway at its address (no password goes anywhere for it). Otherwise, or before a certificate is recorded, the address isn't changed and a repair asks you to set it under **Reconfigure**.
- **Safety:** an off-grid run is saved before the command is sent. A restart while the contactor moves, or a request that was refused (its answer may have been lost) or not confirmed and couldn't be taken back, no longer leaves the house off-grid with nothing watching it: the run is picked up, reconnects at its end time or reconnect level, and isn't counted as a grid outage. A request the gateway never showed taking effect is dropped without an `off_grid_ended` event.
- **Safety:** an off-grid run with a reconnect level no longer goes on blind. It starts only on a recent battery level (one extra read is tried), and reconnects (`reason: no_reading`) once the level hasn't been read for 10 minutes, or 3 polling intervals if longer. Its checks, and the retry of a failed reconnect, now also run every minute while polls fail; the **couldn't reconnect** repair goes once no reconnect is needed any more.
- **Safety:** a discharge (`dispatch_battery_power`, `discharge_only`, and over MQTT) that should stop at the backup reserve, and an off-grid run without `min_soc`, are refused while the reserve hasn't been read. Before, they ran with no floor at all. Pass `min_soc` to run anyway.
- Tesla tariff: a write is confirmed only when Tesla shows the same rates **at the same times**. Before, only the rates were compared, so a tariff Tesla stored with periods at other hours (or days, or season dates) was reported as confirmed, and `only_if_changed` skipped a change of times only. How Tesla lays out the times (ranges split or reordered, zero fields left out) doesn't count as a change.
- Tesla tariff: with `only_if_changed`, rates Tesla never showed (the **Tesla stored a different tariff** repair) are sent again on the next call, not skipped as already sent.
- A change made through the cloud backup is checked only against a full reading. With fast power polling, a power-only reading carried the setting from before the change and could raise the mismatch repair for a change Tesla had applied.

## 2.9.1

- **Home Assistant 2026.1 or newer is required** (was 2025.11).
- **Calibration alert** blueprint: a notification when the Powerwall starts calibrating its battery, with buttons to postpone it or let it run. Needs the Companion app for the buttons and a signed connection to postpone ([Automations](docs/automations.md#blueprints); #42, thanks [@BJReplay](https://github.com/BJReplay) for the idea and the first version).
- **Battery calibrating** now follows a calibration on a Powerwall 3, which never reports `BatteryCalibration`, and says when it started and how the last one ended ([Alerts](docs/alerts.md#battery-calibration); #42, thanks [@GSV3MiaC](https://github.com/GSV3MiaC)).
- **Grid status** and **Grid connected** use a recent cloud reading while the gateway is unreachable and cloud readings are enabled. Local readings still drive outage detection and grid controls ([Cloud backup](docs/cloud-backup.md#how-it-behaves); #44, #45, thanks [@jaymunro](https://github.com/jaymunro)).
- Alerts keep their start times, and the **Alerts** sensor its list, while the gateway times out. Before, every alert could start again once it answered.
- Alerts: `CalibrationRequested` is no advance warning, as 2.9.0 said: it appears as the calibration starts, and its description now says so (#42).
- **… today** energy sensors: a lifetime counter that read a little lower, for a few minutes or after a firmware update, no longer makes today's value jump by the whole counter (59,244 kWh for **Home energy consumed today** on a Powerwall 2) (#43, #47, thanks [@BJReplay](https://github.com/BJReplay) and [@shaggyblue](https://github.com/shaggyblue)).
- Alerts: `SolarChargeOnlyLimited` no longer says grid charging is off. A site can limit grid charging while the switch is on (#47).
- Battery dispatch: re-sizing a running dispatch in the same direction logs the warranty warning once, not on every call.
- Setup: a gateway that refuses its default password (seen on Powerwall 2 gateways since firmware 24.36) gets a message that says so and what to enter, also in reauthentication and Reconfigure.
- Setup help says which password a Powerwall 3 with a Backup Gateway 2 needs (#39, #46, thanks [@jaymunro](https://github.com/jaymunro)), and that a Backup Gateway 1 usually takes the Legacy password set in the Tesla One app (thanks [@BJReplay](https://github.com/BJReplay)).
- MQTT: the status keeps its `alerts` through a reading that came without alert data, and `grid_status` uses the cloud reading as the **Grid status** entity does.
- Docs: dashboard buttons that charge to a level, export to a level, keep the battery from discharging or postpone a calibration ([Dashboards](docs/dashboards.md#charge-and-export-buttons)).
- Docs: a template sensor for what the Powerwall uses itself ([Dashboards](docs/dashboards.md#what-the-powerwall-uses-itself)), and firmware 26.42.2 on the [compatibility list](docs/compatibility.md#firmware) (thanks [@shaggyblue](https://github.com/shaggyblue)).
- **pypowerwall 0.26.0** (was 0.25.0): no false switch to the Wi-Fi fallback after a refused request, and no false "key waiting for confirmation". Home Assistant installs it at the restart after the update.

## 2.9.0

- **MQTT publishing (optional, off by default):** **Configure → MQTT** publishes the readings, settings, status and events through Home Assistant's MQTT integration, for tools outside Home Assistant ([MQTT](docs/mqtt.md)). Nothing in the topics or messages identifies the Powerwall. Without the MQTT integration, a repair says so and everything else keeps working.
- **MQTT commands (optional, off by default):** settings (mode, reserve, grid charging, export) and, with a second switch, battery control (dispatch, freeze, charge or discharge to a level, resume, max backup) from `<base>/cmd/<command>`, through the same checks and limits as the entities and actions, with an optional shared secret and an answer on `<base>/cmd/result`. Retained commands are never run. Going off-grid and site limits aren't offered over MQTT.
- **One device per Powerwall (optional, off by default, #24):** **Configure → Settings → One device per Powerwall** gives each Powerwall and Expansion Pack a device of its own, linked to the gateway's, with its battery pack, fan, solar input and inverter temperature sensors. Entity IDs, history and statistics don't change. Turning it off puts the entities back on the gateway's device and removes the units' devices; turned on again, the same devices come back with their names and areas. A follower Powerwall read after the leader gets its sensors moved to its device once its pack is read, without a reload ([Several Powerwalls](docs/setup.md#one-device-per-powerwall); thanks [@xybu](https://github.com/xybu)).
- **Local only.** After the key is registered, setup asks whether to keep the Tesla sign-in as the cloud backup or remove it. **Configure → Local only** removes the sign-ins later. With no sign-in kept, nothing the integration does reaches Tesla's servers.
- When the gateway keeps refusing the key while the password works, the reauthentication says so and offers a new key first. On a local-only setup, the Tesla sign-in made to register the new key can be removed again afterwards (or kept as the cloud backup, which then turns it on).
- **Connection path** sensor (diagnostic): how the latest reading came (signed connection, its Wi-Fi fallback, Wi-Fi password, cloud backup only, or none). It stays available when the other entities aren't and then shows when the gateway last answered and the settings it last reported, also after a restart.
- While the Powerwall refuses the key, readings continue over its own Wi-Fi with the gateway password, read-only, when a **Wi-Fi fallback address** is set. Settings can't be changed over it.
- Entities that need a cloud backup (Storm Watch, the off-grid reserve, Wall Connectors), the Tesla tariff's, and over the Wi-Fi password connection the settings, are now removed when the backup or the tariff is turned off, rather than left unavailable. They come back when it's turned on again.
- **Energy flows** no longer lose the time the gateway couldn't be read, nor a Home Assistant restart: at the next full reading, what the gateway's lifetime counters gained meanwhile (less what the readings already counted) is split into the flows in the same order, each capped by what the counters show. Gaps over 24 hours, or a counter that went down, aren't filled.
- **Setup health** and diagnostics show how the gateway answered in the last hour (`read_times`): how long full and power-only reads took, how many failed or timed out, over which connection path, how late Home Assistant's event loop ran, and how old the battery level was at battery dispatch renewals. To tell a slow link from a refused key or a busy Home Assistant without debug logs.
- **Cloud readings while the gateway is unreachable** now also covers **Battery energy remaining** and **Battery full capacity** (the pair Predbat reads), on the gateway's own scale, marked `source: cloud` like the others.
- Battery dispatch: commands are sent in steps of at most 2 minutes (was 5) and renewed every 30 seconds (was 60), so if Home Assistant crashes or hangs the Powerwall returns to normal within 2 minutes. Three failed renewals in a row still end the session before the last command runs out.
- Battery dispatch: **Battery level may be this old** (Settings → Battery dispatch, 1–5 minutes, default 2) sets how old the battery level may be for a charge or discharge to start or renew; still never less than 2½ polling intervals.
- **Off-grid as a last resort to limit solar (opt-in):** `go_off_grid` takes `curtailment: true`, for solar on the Powerwall's own inputs; such a run reconnects at 40 % (or the backup reserve, if higher), at midnight, and after a daily limit (`daily_limit_minutes`, default 6 hours, kept across restarts). `reconnect_grid` with `curtailment_only: true` ends only such a run. The **Stop exporting at negative feed-in prices** blueprint has it as an optional last step (off by default) when the Powerwall still exports with export set to *never*. Contactor wear and warranty: see [Safety](docs/safety.md#going-off-grid).
- **`freeze_battery`:** runs the battery one way only, at the power the readings call for: `charge_only` charges from the solar the home doesn't use and never discharges, `discharge_only` covers the home and never charges (surplus solar is exported). For Predbat's freeze charging and freeze exporting: the [Predbat example](examples/predbat_apps.yaml) now uses it instead of a 0 W hold, so freeze exporting runs the home from the battery. It runs as a dispatch, holds at its battery limit or without a fresh reading rather than ending, and is offered over MQTT as `freeze`.
- Battery dispatch: **Turn on grid charging for a charge** (Settings → Battery dispatch, off by default): a charge dispatch, also `charge_to`, turns on **Grid charging** if it's off and turns it off again when the dispatch ends, unless it was changed meanwhile. If Home Assistant stops first, it's turned off after the restart.
- Battery dispatch: before a charge or discharge stops renewing (or a new one is refused) because the battery level is too old, the level is read once more (or the poll already running is waited for), so one late poll on a slow connection doesn't end it. It still never runs on an old level.
- Every full reading checks that the gateway at the address is this Powerwall (its ID). If another one answers there, for example after the router gave the address to another device, nothing is read from it or sent to it, and a repair says so until the right gateway answers again.
- Alerts: descriptions for `BMS_a083_Nvram_Filecache` and `PWS_a091_NvmmMigrateStuck`, notices seen on a Powerwall 3 and its Expansion Pack since firmware 26.42.1. Tesla doesn't say what they mean, so the descriptions only restate the codes. And `SolarChargeOnlyLimited`, a status: a charge was asked for while only solar may charge the battery (grid charging off), seen during a charging dispatch and a max backup at night (#36, thanks [@shaggyblue](https://github.com/shaggyblue)).
- Alerts: descriptions for `PWS_a082_PowerLimits` and `HighControlLoopJitter`, notices seen briefly while exporting at full power up to a site export limit (#37, thanks benv666).
- Alerts: `RampRateLimited` is now a status: it came and went about 50 times while a Powerwall 3 charged from the grid in a Storm Watch event, each time as an unknown notice that changed the **Alerts** level and fired an alert event. `PWS_a007_MciPvIrrationalABC`, seen for half an hour around sunrise, is a notice. Both on firmware 26.42.1; Tesla doesn't say what they mean, so the descriptions only restate the codes (#40, thanks [@shaggyblue](https://github.com/shaggyblue)).
- **Backup event:** when the gateway replaces a running event with a later-starting one of the same kind, as it did when a weather warning was updated during a Storm Watch event, `start` keeps the time the event first began. With a cloud backup, a change of **Storm Watch active** (read every 30 minutes) has the gateway's backup events read at the next poll rather than up to 5 minutes later (#40, thanks [@shaggyblue](https://github.com/shaggyblue)).
- Alerts: a description for `CalibrationRequested`, a status. On a Powerwall 3 (firmware 26.34.3) it was listed all day before a battery calibration and while it ran; the calibration ran the battery almost empty, exporting at full power whatever the operation mode and export settings. The description says so, so an unexpected export can be told from a fault.
- Requires aiopytedapi 0.2.0 (was 0.1.x). Nothing changes for what this integration reads through it; Home Assistant installs it at the restart after the update.
- Fix: **Home power** no longer reads below 0 W. The gateway's load reading dips below zero for a moment now and then; the energy flows already counted it as 0.
- Fix: **Unlink a cloud backup** removed the Tesla account from the integration, but its saved sign-in tokens stayed in the integration's folder. They're now removed too, unless another Powerwall entry uses the same account.
- **Register a new signed key** asks before it starts, and the reauthentication it starts has **Cancel: keep the current key**, so a click by mistake can be undone from the card. **Sign in to Tesla Fleet or Teslemetry** does the same, with **Cancel: change nothing** (also when a repair started it).
- Fix: **Settings → Advanced** showed its note on how to get the **Tesla tariff** option also once a cloud backup was set up, with the asterisks of its formatting showing. It now shows only without a cloud backup, as plain text.
- Docs: the **Connection alert** blueprint's import button pointed to a release that doesn't exist (2.8.2); it now imports from 2.8.3.
- Docs: a real Storm Watch event is reported working on firmware 26.42.1 (Powerwall 3 + Expansion Pack, Backup Gateway 3): Storm Watch turned on through the Owner API, **Backup event** for it and for a max backup started in the Tesla app, **Storm Watch active**, and grid charging changed from Home Assistant (#40, thanks [@shaggyblue](https://github.com/shaggyblue)).

## 2.8.3

- **Setup without the customer password, over the Powerwall's own Wi-Fi.** When the gateway refuses its customer login (its customer password was changed, for example by an installer, and nobody knows it) but the gateway address is the Powerwall's own Wi-Fi (`192.168.91.1`), which takes the sticker password with no customer login, setup now offers the **Wi-Fi password** connection instead of stopping at "The gateway refused this password". It reads everything; settings go through a Tesla account. Entering the customer password instead is still offered, for a signed connection. The refused-password message says how to get there (#23, thanks [@MattJBeard](https://github.com/MattJBeard)).
- Fix: **Reconfigure** reported a refused password as "key not accepted", because the signed connection check logs in first. It now says the password was refused (or that the gateway locked its login after too many attempts). A refused **customer password** is shown at its own field, with its own message, in setup, reauthentication and Reconfigure.
- Docs: Predbat says what the 0 W freeze dispatch does: close to Predbat's freeze charging (surplus solar is exported rather than stored), but for freeze exporting the home runs from the grid instead of the battery; `support_discharge_freeze: False` avoids it.
- Docs: firmware 26.42.1 is reported working on a Powerwall 3 + Expansion Pack with a Backup Gateway 3 (US): signed connection, readings, solar inputs and changing settings locally (#36, thanks [@shaggyblue](https://github.com/shaggyblue)).

## 2.8.2

- **A battery dispatch stops when the battery level can't be read.** Its limits (`min_soc`, `max_soc`, the `charge_to` / `discharge_to` target and the backup reserve floor) are checked against the battery level, and the Powerwall ignores its own reserve during a dispatch. Before, a dispatch kept being renewed while the gateway gave no battery level. Now a charge or discharge isn't started or renewed once the level is 2 minutes old (or 2½ polling intervals, if longer): a new one, or a planner's re-send, is refused with an error, and a running one ends with reason `battery_level_unknown` when its last command has run out. A short gap doesn't end it, and a 0 W hold is still allowed.
- **Customer password (optional) in setup, reauthentication and Reconfigure,** for gateways whose customer login password was changed and no longer matches the sticker (for example by an installer). When set, it's used as it is for that login (polling, the signed connection and the new gateway status reads); the sticker password is still used for the Powerwall's Wi-Fi, and is then checked at the Wi-Fi fallback address when one is entered and answers. It's redacted in diagnostics, which say whether one is set, and reauthentication keeps it unless you clear it (#23, thanks [@MattJBeard](https://github.com/MattJBeard)).
- **Fewer identifiers in the log:** warning and error messages mask DINs, serial numbers, MAC and IP addresses, site IDs, email addresses and tokens in library and Tesla error texts, including the error a failed poll logs, and pypowerwall's and aiopytedapi's own log messages (pypowerwall's errors name the gateway's address); a missing follower Powerwall is logged as a count, not its serial; and the gateway-unreachable, Wi-Fi fallback, address-change and setup messages name the entry, with the DIN in its title masked, instead of an address. **Enable debug logging** on the integration's page no longer switches on pypowerwall's debug log, which records the gateway's data unredacted (customer details, serial numbers); Troubleshooting and the bug report form now ask for diagnostics first, and for `pypowerwall: debug` only when needed.
- **Energy flows count solar into the battery before the home,** as Tesla's own counters (the Tesla app, tesla_fleet, Teslemetry) and Home Assistant's Energy dashboard do. Before, while the home drew from the grid and the battery charged at the same time (time-based control storing solar off-peak, or grid charging with the sun up), solar was counted as running the home and the grid as charging the battery, the other way round from Tesla's figures. Nothing else changes: when the grid isn't supplying power while the battery charges, the split is the same. Counters already recorded stay as they are (thanks [@xybu](https://github.com/xybu), #33).
- **New: Battery energy charged (net) and Battery energy discharged (net),** the battery counted the way the Tesla app does. The gateway's battery counters count some energy both ways at once: while the battery only discharges, its charged counter still creeps up, and the other way round, so both read higher than the app, by about 0.3–0.8 kWh a day each way on a Powerwall 3 with an Expansion Pack. Tesla nets charged against discharged in 5-minute windows; these sensors do the same with the gateway's counters, and matched Tesla's daily totals to within a few hundredths of a kWh over eight days. They start from the gateway's counters and are kept across restarts. The Energy dashboard guide now recommends them for the battery; the gateway's own counters are unchanged, and a dashboard already using them still nets correctly. `import_battery_history` has a new `net` option to copy earlier history into the net pair after switching (#35, thanks [@shaggyblue](https://github.com/shaggyblue)).
- **A repair when the Wi-Fi fallback address can't be reached:** it's checked every 30 minutes in the background, and a repair appears when an address that has answered before goes an hour without an answer (for example when Home Assistant is no longer on the Powerwall's Wi-Fi). An address that has never answered raises none: setup used to fill in `192.168.91.1` whether or not Home Assistant could reach it, and setup now leaves the field empty unless you enter it. It clears itself once the address answers, or when you clear the address under **Reconfigure**. **Setup health** shows the last result as `wifi_fallback_reachable`.
- **Battery round-trip efficiency explains itself:** new attributes show the lifetime counters it divides (`charged_kwh`, `discharged_kwh`), what it measures (`basis: battery_side_lifetime`, so the Powerwall's conversion losses aren't in it, which is why it reads in the high 90s), and `unknown_reason` when it's unknown. The figure itself is unchanged.
- **New blueprint: Connection alert.** A notification when Home Assistant hasn't reached the gateway for a while (10 minutes by default), or when the gateway has been on its cellular connection because its Wi-Fi or Ethernet internet is down, and when the connection is back. Without a cloud backup, Setup health turning unavailable counts as unreachable.
- Fix: **Backup time remaining** counted the bottom 5 % of the battery that the Tesla app hides, so it read about 5 % of the capacity too long, and still showed hours left at 0 %. The Powerwall stops at the app's 0 %, in an outage too, so the time now counts only the energy above it. **Battery energy remaining** keeps the gateway's figure (it pairs with **Battery full capacity**) and gains a `usable_kwh` attribute.
- Fix: with **Fast polling for power**, the energy flow sensors went back slightly after every reload or restart: what they had counted since the last full read wasn't saved yet. They are now saved when the integration unloads and when Home Assistant stops.
- Fix: the energy flow sensors stopped counting when the **polling interval** was raised to about 5 minutes (options apply it without a reload). The longest gap between readings that still counts now follows the new interval; before, most readings at a 300 s interval were taken as gaps and not counted.
- Fix: reauthentication (or **Register a new key** from the options) ended in "already configured" when the last connection check failed, for example because the gateway was away for a moment. Submitting took it back to the new-setup gateway step, and a newly registered key the Powerwall had just confirmed was deleted. Now **Try again** repeats the check with the same key and passwords, and **Start over** goes back to the reauthentication menu to pick another method. A new key made there and then not used is removed.
- Fix: alert repairs from before 2.8.1 were named after the gateway's DIN, which contains its serial number. Home Assistant keeps such a repair, inactive, after a restart, so it stayed in every diagnostics download. They're now removed when the integration starts (#35).
- Fix: the **Bug report** form was missing from the new-issue page: GitHub doesn't allow "None" as a dropdown choice. It's now "No cloud backup" (#35).
- Fix: the **Alert** event entity fired the last reading's alert changes again when the entities were updated without a new reading (an options change, a tariff read or write, or the result of a gateway command), so automations on it could run twice.
- Fix: a battery pack's alerts no longer clear when the pack is missing from one reading (a failed vitals read, or a follower Powerwall 3 that is away for a while). They used to clear and come back with a new start time, which also removed their repair and restarted the time before an alert counts as a problem.
- Docs: the evcc, EMHASS and HAEO pages say the battery capacity is the total of all Powerwalls and Expansion Packs (13.5 kWh each), not one unit's. Checked against Predbat v9.9.0, evcc 0.319.1, EMHASS v0.18.11 and HAEO v0.5.1: the settings and sensors the examples use are unchanged.
- Docs: Configuration says that changing **Fast polling interval for power** also reloads the integration (ending a running dispatch), and that only the signed connection asks to reauthenticate; Events lists the **Stop battery dispatch** and **Reconnect to the grid** buttons as the source of `stopped` and `requested`.
- Docs: running a heat pump with the **Run a load on surplus solar** blueprint (what to use as the load, settings, and avoiding compressor short cycling).
- Docs: the hardware report form asks for the gateway type and what nobody has confirmed yet (Powerwall+ fans and solar inputs, Powerwall 2 with a Backup Gateway 2, follower inverter temperatures, Powerwall 3 three-phase, and the 2.8 gateway status sensors), and takes an optional diagnostics file.
- Releases attach `tesla_tedapi.zip`, which HACS now installs (`zip_release`), so the download count shows on the release page and in the README. 2.7.0, 2.8.0 and 2.8.1 have the zip too; once 2.8.3 is out, HACS can't install a version older than 2.7.0, because those releases have no zip.

## 2.8.1

- **`BMS_a023_SW_Assertion` is a notice again, not a warning:** a healthy Powerwall 3 and its Expansion Pack reported it for days after a firmware update, so it turned **Problem** on and raised a repair that never cleared. It's still listed under the alerts (thanks [@shaggyblue](https://github.com/shaggyblue), #29).
- **Diagnostics downloads no longer show the gateway's serial number:** the repair raised for a lasting alert was named after the gateway's DIN, and Home Assistant lists repair names in every diagnostics download. It's now named after the integration entry (#29).
- **Tariff sell price and Sell tariff no longer read 0 when the feed-in tariff has its own seasons:** Tesla keeps the sell tariff's seasons separately, and a flat feed-in price in one year-round season next to buy rates with a summer and a winter read $0.00. Each side now uses its own seasons and periods, also for the sensor's `season` and `period` attributes and the calendar (thanks [@xybu](https://github.com/xybu), #31).
- Docs: a Powerwall 3 with an Expansion Pack and a Backup Gateway 3 (firmware 26.34.3, US) is reported working over the signed connection: key registration, readings, solar inputs, and changing the operation mode, reserve and export locally. Its site export limit and network status read correctly (thanks [@shaggyblue](https://github.com/shaggyblue), #30).

## 2.8.0

- **Six new blueprints** (Automations → Blueprints, one-click import):
  - **Backup reserve schedule:** one reserve during a time window and another after it, on the days you choose. No dispatch.
  - **Low battery alert:** a notification when the battery falls below a level while the grid is down (or at any time).
  - **Shed loads during a grid outage:** turns off the loads you choose when the grid has been down for a few minutes, or once the battery falls below a level, and puts them back the way they were when the grid returns.
  - **Full battery before a storm:** starts a max backup when a weather warning (or a calendar with planned outages) turns on, and ends it when the warning clears. Needs a signed connection.
  - **Run a load on surplus solar:** turns a load on while the battery is nearly full and the house still exports, and off when the house imports or the battery falls below a level.
  - **Problem alert:** a notification when the **Problem** sensor turns on, with what the Powerwall reports, and when it clears.
- **Five more gateway alerts are recognised:** `BMS_a023_SW_Assertion` (warning: it now counts toward **Problem** if it lasts, so the **Problem alert** blueprint reports it), and `OpticasterRetry`, `EVSEMIA`, `UserEVSEMIA` and `EVSENotChargingWhenAllowed` (notice).
- **Diagnostics downloads no longer show the gateway's address or the key file's path:** the home network address, the Wi-Fi fallback address and the signed key's path are redacted, also where they appear in a message.
- **Works with energy planners**, locally through battery dispatch:
  - **Predbat:** a ready-made `apps.yaml` ([`examples/predbat_apps.yaml`](examples/predbat_apps.yaml)); see [Predbat](docs/predbat.md).
  - **EMHASS and HAEO:** the **Follow an energy plan** blueprint charges, exports or holds the battery when the plan trades with the grid, and leaves the Powerwall to its normal operation otherwise; see [EMHASS](docs/emhass.md) and [HAEO](docs/haeo.md).
  - **evcc:** scripts for its Home Assistant battery meter ([`examples/evcc_scripts.yaml`](examples/evcc_scripts.yaml)); see [evcc](docs/evcc.md).
- **Network status, site limits, calibration delay and registered keys** (new, local):
  - Sensors: **Network connection** (Wi-Fi, Ethernet or cellular), **Wi-Fi signal**, **Cellular signal**, internet connectivity per interface, **Site import limit**, **Site export limit**, **Registered keys** and **Calibration delays left** (where the firmware reports it).
  - Actions (signed connection): `set_site_limit`, `delay_battery_calibration` and `remove_registered_key`; see [Actions](docs/actions.md).
  - These use the new [aiopytedapi](https://pypi.org/project/aiopytedapi/) library alongside pypowerwall. A Powerwall 2 reports its network status over the Gateway Wi-Fi only (set a Wi-Fi fallback address). Diagnostics redact the key fingerprints.
- **Inverter temperatures of follower Powerwall 3s:** **Inverter 2 ambient temperature** and **Inverter 2 heatsink temperature** (and so on), numbered like their fans. The leader's sensors don't change (thanks [@xybu](https://github.com/xybu)).
- **Setup tries the full gateway password when the gateway refuses its last 5 characters**, and remembers which one works (some gateways other than a Backup Gateway 1 take only the full password; thanks [@MattJBeard](https://github.com/MattJBeard)). A refused password is now explained in the debug log: the HTTP status and the gateway's part number, never the password.
- **A dispatch re-sent at the same power** (as Predbat does every 5 minutes) no longer logs the warranty and grid charging warnings again; they're logged when the dispatch starts or its power changes.
- **An internet outage no longer asks you to sign in to Tesla again:** a cloud backup failure only counts toward that repair while Tesla's server answers. The repair also says it clears itself after the next successful check.
- Docs: a Powerwall 3 in the United Kingdom (firmware 26.34.3) is reported working over the signed connection: key registration, readings and changing settings locally (thanks [@meteosat007](https://github.com/meteosat007)).
- Docs: four Powerwall 3s on a Backup Gateway 2 (firmware 26.34.3) are reported working over the signed connection, and battery dispatches kept to the site import and export limits set by the installer (thanks [@acbcarneiro](https://github.com/acbcarneiro)).
- Docs: the blueprints are grouped by use, and the blueprint import links point to this release.
- Docs: Powerwall 2 with a Backup Gateway 1 (firmware 26.34.2) is reported working over the signed connection: setup, readings, settings, battery dispatch, max backup, and going off-grid with the timed and the manual reconnect (thanks [@BJReplay](https://github.com/BJReplay)). Fan speed sensors are documented as Powerwall 3 and Powerwall+ only: a Powerwall 2 without the built-in solar inverter has none.

## 2.7.0

- **Energy flows:** seven new energy sensors (solar to home, battery and grid; battery to home and grid; grid to home and battery), in kWh, attributed from the gateway's power readings. Local, no cloud. They count from this version on.
- **Battery economics:** **Battery round-trip efficiency** (*unknown* above 100 %, where the counters don't cover the same energy), **Battery capacity trend** (% of rated capacity per year, from one sample a day; shown after 30 samples over 90 days) and **Battery warranty level date (estimate)**.
- **Per-phase and meter sensors**, where the gateway reports them: **Grid voltage L1–L3**, **Home voltage L1–L3** (disabled by default), and for each current transformer of the gateway's meters power, current and reactive power (the last two disabled by default). Only phases and current transformers in use get sensors.
- **Fast polling for power** (new option, off by default): reads power, battery level and grid status every 5–60 s, between the full reads at the polling interval. Dispatch limits and `charge_to` / `discharge_to` targets react at that pace too. Changing it reloads the integration.
- **Wall Connector sensors** (power, state, fault state) from the cloud backup, for sites that have one.
- **Tesla tariff entities** (with the Tesla tariff option): **Tariff buy price** and **Tariff sell price** sensors, and **Buy tariff** / **Sell tariff** calendars.
- **Cloud readings while the gateway is unreachable** (new option, off by default): power and battery level then come from the cloud backup, marked `source: cloud` with a `last_updated` time, instead of going *unavailable*.
- **Fewer entities up front:** detail readings move to the device page's *Diagnostic* section: **Grid voltage**, **Grid frequency**, the per-phase voltages, the meter sensors, **Battery state of energy**, **Battery full capacity**, each pack's capacity and temperature, and **Tesla tariff**. Entity IDs don't change, and dashboards and automations keep working. On new installs the meter power sensors and the six *today* energy sensors are disabled by default (the Energy dashboard gives the same daily totals); existing installs keep theirs.
- Docs: the new features in the README, Energy dashboard (tariff price sensors as price entities), Tesla tariff (price sensors and calendars), Cloud backup (live status), How it works, Compatibility, FAQ, Troubleshooting and Migration pages, and an **Energy flows** card in Dashboards and the example dashboard. Entities and FAQ explain why the flows don't add up to **Home energy consumed** and what **Battery round-trip efficiency** measures.

Fixes and changes:

- **Battery calibrating** binary sensor, on while the Powerwall calibrates its charge level. Six more gateway alerts are recognised: `BatteryCalibration`, `RealPowerConfigLimited`, `GridCodesWrite` and `PodCommissionTime` (status), and `BatteryComms` and `SolarMeterComms` (warning: they now count toward **Problem** if they last).
- **pypowerwall 0.25.0** (was 0.23.1): **Gateway last started** now works on Powerwall 2 gateways that left it empty, and battery energy counters no longer dip to 0 after a failed read. A gateway that stalls now shows as a gap after about a minute instead of frozen readings; a stall no longer counts as a refused key (no *set up access again* prompt), and an unreadable gateway config is no longer taken as dropped settings (nothing is written back).
- **Powerwall 2:** each battery's temperature sensor now shows the Powerwall's thermal controller reading. The inverter temperature sensors (Powerwall 3 only) are no longer created on a Powerwall 2.
- **A cleared Wi-Fi fallback address stays cleared** at setup and in **Reconfigure** (it came back as `192.168.91.1`), and a cleared key path in **Reconfigure** now switches to the Wi-Fi password connection as intended.
- **Two packs of the same model no longer share a name.** With two Powerwall 3s or two Expansion Packs, both were called *Powerwall 3* (or *Expansion Pack*): their sensors had the same names, **Battery full capacity** and **Alerts** listed only one of them in their attributes, and when both had an alert one pack's alerts were dropped. The further ones are now numbered (*Powerwall 3 (2)*), the leader's first, and a pack keeps its name. Entity IDs don't change; the second pack's sensors get the new name after a restart.
- **A command that fails inside the connection is reported like a refusal.** A battery dispatch, resume, max backup or grid command that got no answer raised an error the integration didn't expect: a dispatch session's failed renewals weren't counted (it showed as running until its end time instead of ending with *connection lost*), a failed automatic grid reconnect raised no repair, and a failed resume could stop the entry unloading.
- **Register a new signed key now makes a new key.** It registered the key already in use again, so an exposed key couldn't be replaced. The new key is kept in a file of its own (`tedapi_rsa_private_<fingerprint>.pem`) and the entry switches to it once the Powerwall has confirmed it; the old key file is then removed (unless another Powerwall set up here uses it), and a new key that is never confirmed is removed again. The Powerwall itself keeps trusting the old key.
- **Uploading a key no longer writes over the key in use.** An upload replaced `tedapi_rsa_private.pem` before the key was checked against the Powerwall (also another Powerwall's key in the same folder), leaving a `.bak` copy. A different key now gets a file of its own, and the entry only changes once the connection works with it.
- **Reconfigure** shows the *older pypowerwall* message too (it ended in *Unknown error*).
- **An older pypowerwall from another integration is caught:** Home Assistant runs one pypowerwall for all integrations. With another custom integration that pins an older one (such as ha-pypowerwall) still installed, setup could pass and every poll fail: readings *unavailable*, only the cloud backup's settings working, then a request to set up access again. Setup and the integration's start now check the loaded pypowerwall and say what to do (remove the other integration and restart). The connection check in setup and polling build the client from the same arguments, and a client that refuses its own arguments is logged once and no longer counted as a refused key.
- **Powerwall 2 with a Backup Gateway 1** reported working (firmware 26.34.2): signed connection, readings, backup reserve, battery dispatch and `charge_to`. Several of the fixes above came out of that report. Thanks to [@BJReplay](https://github.com/BJReplay) for reporting and testing.
- **Diagnostics hide more:** downloads no longer show MAC addresses (wherever they are, such as a meter's `server_name`), a meter's `short_id`, the site's state, distributor, utility, retailer and commission date, the tariff's plan and retailer names (periods and prices stay), the OAuth application ID, or the end of a pack's serial in its name (packs are numbered). Country, grid code and time zone stay. If you shared a download from an earlier version, check it.

Fixes and changes from 2.6.5 (not released on its own):

- **Power sensors no longer show a false 0 W.** When the gateway's meters can't be read, pypowerwall reports 0 W for solar, battery, grid and home. Those readings were recorded as real. They now show as *unknown* until the meters answer again; a reading the meters did give is kept.
- **Battery dispatch: stopping or restarting Home Assistant hands the battery back at once** and fires `tesla_tedapi_dispatch_ended` (reason `unloaded`). Before, the Powerwall kept charging or discharging until the last command expired (up to 5 minutes) and no event was fired.
- A setting change, dispatch or grid command that runs while a poll fails no longer loses the gateway connection half-way (and falls back to the cloud, or fails, for no reason).
- **Battery health while a follower Powerwall 3 is missing from the readings** now covers the whole system: the system's full capacity ÷ (13.5 kWh × every pack in the gateway's configuration). New attribute `packs_read`; `packs` and `warranty_kwh` count every pack.
- **Signed connection on the Powerwall's own Wi-Fi (`192.168.91.1`):** follower Powerwall 3s are now read over that same address. Before, they were only read with a Wi-Fi fallback address, which can't be set to the address already in use. If one stays missing, the repair now says to check that Wi-Fi instead of mentioning a fallback address you never set.
- **Several Powerwall 3s: the leader comes first.** *Fan A*/*B*, *Solar input A–F*, grid voltage and frequency and the inverter temperatures are always the leader's; the followers' are numbered (*Fan 2A*). Before, the order followed the serial numbers, so they could swap when a follower appeared or dropped out. ⚠️ If your follower's serial number sorts before the leader's, its *Fan A* and *Fan 2A* (and solar inputs) swap once with this update.
- The *Powerwall 3 is missing* repair no longer counts a failed vitals read (no Powerwall 3 in it at all) as a missing follower.

## 2.6.4

- **Battery health with several Powerwall 3s** no longer reads about 160 %. It divided the whole system's capacity by only the packs the integration could read; on the signed connection that leaves out follower Powerwall 3s. It now uses the capacity of the packs it reads.
- **New repair: *A Powerwall 3 is missing from the readings*.** With several Powerwall 3s on the signed connection, the followers are reached through the leader and read over the Powerwall's own Wi-Fi only. When one stays missing (10 polls in a row), the repair says how to add the **Wi-Fi fallback address**. It clears by itself once the followers appear. Diagnostics show how many are missing.
- **Battery dispatch:** a charge draws from the grid only while **Grid charging** is on. The integration now logs a warning when a charge starts with it off, and the Actions and Safety pages say so.
- **Tesla tariff is easier to find:** the **Advanced** section of **Settings** says the option appears once a cloud backup is set up, and the Tesla tariff page gives the steps. The **Wi-Fi fallback address** help now says it's also used for follower Powerwall 3s.

- Docs: **Which connection and which sign-in?** A new section at the top of Setup explains the two connections, **signed (v1r)** and **Wi-Fi password** (both use the gateway's local interface, TEDAPI), and the three sign-ins for the signed one: **Tesla account**, **Teslemetry** or **Tesla Fleet**. Pick one; it's needed once to register the key, then only as the optional cloud backup. The Wi-Fi password connection needs no sign-in. The README, Quick start and FAQ now say the same.
- **Compatibility:** Powerwall 3 firmware 26.34.2 and 26.34.3 added as working.
- **Entities:** with several Powerwall 3s, the next inverters' fans are *Fan 2A*, *Fan 2B* and so on. **Firmware version**'s `previous_version` and `updated_at` stay empty until a firmware update has been seen.

## 2.6.3

- **Backup Gateway 1** (part number `1118431-…`): setup recognises it and logs in with the full gateway password. Early Gateway 1 units refuse the last-5-characters login that other gateways use, so setup said the password was wrong (or, after several tries, that it couldn't reach the Powerwall).
- **Gateway login lockouts:** after too many wrong passwords the gateway refuses logins for a few minutes. Setup now says so (*"The gateway is refusing logins after too many attempts"*) instead of *"Could not reach the Powerwall"*.
- **A refused dispatch shows the gateway's reason**, with its status code, in the error itself. Before, the reason was only in the log.
- **Solar input sensors with nothing connected** (for example with an external inverter) no longer show as *unavailable*. Sensors that older versions created for such inputs are removed at startup when their recorded power never reached 20 W. A standing reading of 1 W no longer counts as an input in use. Inputs that are in use keep their sensors after a restart at night, showing 0 W instead of *unavailable* until morning.
- Setup's password help now asks for the **whole** gateway password (most gateways also take its last 5 characters; a Backup Gateway 1 needs the whole one). It used to ask for the last 5 characters first.
- Docs: brought up to date for 2.6.3 (Backup Gateway 1, lockouts, dispatch errors, solar inputs), wording cleaned up, and the blueprint import links point to this release (the power inputs changed in 2.6.2).
- **Now in the HACS default store.** Search for **Tesla Powerwall TEDAPI** in HACS; you no longer need to add it as a custom repository. The README badge says *HACS: Default*, and the install steps no longer mention a custom repository.

## 2.6.2

- **Battery dispatch up to 30 kW.** `dispatch_battery_power`, `charge_to`, `discharge_to` and **Largest dispatch power** now go up to 30,000 W (was 10,000 W), for systems with several Powerwalls. **Largest dispatch power** still defaults to 10,000 W (what one Powerwall 3 accepts): raise it to what your system and grid connection allow. Within it the Powerwall decides: it refuses what it can't deliver (one Powerwall 3 refuses more than 10,000 W), and the error now says so. The blueprints' power inputs go up to 30,000 W too.
- **Security: DHCP discovery no longer sends your gateway password to a discovered device.** Before, any device on your network announcing a Powerwall-like hostname was sent the password of every Powerwall you'd set up, to check whether it was one of them. Now a gateway is recognised by its network (MAC) address only. The integration learns it the first time it sees the gateway at the address it already uses, or when you add a discovered gateway with its password. An unknown device is offered under **Discovered**, where you enter the password yourself. Reconfiguring the gateway to a new address clears the MAC addresses learnt so far; they're learnt again at the new address.
- **Disclaimer** in the README and on the Safety page: provided as is, you're responsible for how you use it. The **Largest dispatch power** setting now says that raising it is your responsibility.
- Docs: a **Battery dispatch: start here** section on the Actions page (with an example), and pointers to it from the README and Quick start.

## 2.6.1

- The **Reauthenticate** card no longer shows a translation error (`MISSING_VALUE` for `{host}`): the sign-in, new key and reconfigure flows now give their title the gateway address.
- No more log warning *"has an update listener and should use it for scheduling a reload"* (it stops working in Home Assistant 2026.12) after a sign-in, reauthentication or reconfigure: the integration's own update listener now does the reload.
- The *Sign in to Tesla Fleet or Teslemetry* repair (and the two Fleet API backup repairs) now stays until the sign-in has worked. Before, it disappeared as soon as you opened it, even if you closed the sign-in without finishing.

## 2.6.0

- **Tesla Fleet and Teslemetry sign-in here.** The Fleet API cloud backup and key registration now use a sign-in made in this integration: **Tesla Fleet** (your own Tesla developer app, through Home Assistant's application credentials) or **Teslemetry** (an access token). They no longer use the Tesla Fleet or Teslemetry integration's sign-in. ⚠️ If your cloud backup was *Tesla Fleet*, a repair asks you to sign in once; your cloud backup choice is kept, and a linked Owner API account keeps working meanwhile. New: **Configure → Sign in to Tesla Fleet or Teslemetry**, and setup's sign-in step offers all three (Tesla account, Tesla Fleet, Teslemetry).
- Tesla Fleet: the developer app's credentials are added with Home Assistant's own *Add application credentials* dialog. A developer app whose domain isn't registered with Tesla for the account's region (HTTP 412) gets its own message; an account served from another region (HTTP 421) is found by itself. Teslemetry: the sign-in uses the account's regional server, and the docs say where to get the access token (it isn't refreshed).
- **`import_battery_history`:** `source_charged` and `source_discharged` are now required (an energy sensor picker); the sources are no longer looked up automatically.
- Storm Watch and the other cloud-only values come from a Fleet API backup every 30 minutes (as from the Owner API), not every minute.
- **Buttons** (signed connection): **Stop battery dispatch**, **Cancel max backup** and **Reconnect to the grid**, for dashboards. Each does the same as the matching action (`resume_battery_operation`, `cancel_max_backup`, `reconnect_grid`), and is unavailable while the gateway can't be reached. There's no button to go off-grid or to start a dispatch or max backup: those need a duration and limits, so they stay actions.
- Device page updates use Home Assistant's per-entry device lookup, which removes the deprecation warning in the log (the old lookup stops working in 2027.8).
- **Home Assistant 2025.11 or newer is required** (was 2025.1). Only Home Assistant releases from the last 12 months are supported.
- The manifest lists the integration's category (Energy: solar & batteries), which clears the HACS validation warning.
- Setup: with the Wi-Fi password only, a refused password now says so (and that the password alone works only over the Powerwall's own Wi-Fi), instead of "Could not reach the Powerwall".
- Docs: installing starts with searching for the integration in HACS; adding it as a custom repository is the fallback.
- Docs: the dashboard examples use the new buttons, and the Energy dashboard and Troubleshooting pages no longer make claims about how accurate the gateway's grid counters are.

## 2.5.1

- **Settings apply without a reload.** Polling interval, restore, alert and dispatch options and the diagnostics option now take effect straight away, so a running battery dispatch carries on. The Tesla tariff option, the cloud backup, a linked account and the connection still reload the integration.
- **Settings form in sections:** General, Alerts, Battery dispatch, Advanced.
- **In your language:** alert descriptions, the **Active alerts** summary and the Logbook messages (dispatch and off-grid end reasons included) follow Home Assistant's language.
- **Grid status** is now an enum sensor with translated states and icons. ⚠️ Its states are now lower case: `up`, `down`, `syncing` (were `UP`, `DOWN`, `SYNCING`). Update automations that compare its state. The `grid_status` attribute of **Grid connected** is unchanged.
- **Device page** shows the model (*Powerwall 3*) and the gateway's part number, and the firmware version updates without a restart.
- **Smaller database:** attributes that change on nearly every reading (pack temperatures and remaining energy, grid counter check figures, Setup health checks, fan duty, alert details) are no longer recorded. **Battery full capacity** no longer has each pack's `remaining_kwh` (it's on each pack's capacity sensor).
- **Energy counter reset:** a lifetime counter that stays lower for 10 readings in a row is taken as a real reset (for example a replaced gateway) instead of being ignored until a restart.
- **Documentation reorganised.** The README is now a short overview with a quick start; the details moved to [`docs/`](docs/README.md), one page per topic.
- New pages: **Quick start**, **Migrating from another integration** (keeping Energy dashboard history, which integrations can stay), **Energy dashboard** (which sensor goes where), **Dashboards** (ready-to-paste cards), **Events** (every event and its data), **Compatibility** (models, features, firmware), **FAQ**, and **Tesla tariff** (the write format, dry run and read-back, previously only in the wiki).
- **Troubleshooting** now lists every repair and the exact error messages from the UI.
- **Alerts** lists every known alert code with its severity and description.
- `examples/automations.yaml` uses entity IDs without an area, and a new `examples/dashboard.yaml` is a complete dashboard.
- Blueprint import links all point to the same release.
- New issue form for **hardware reports**, and the bug report asks for model, firmware and connection separately.
- The `set_tariff` field help and its format error now point to the docs instead of the wiki.

## 2.5.0

- **Blueprint "Dynamic price tariff":** every 30 minutes it turns a price forecast (Amber by default; Octopus, Nord Pool and others by setting the attribute and key names) into Tesla's tariff for the next 24 hours and sends it with `set_tariff`, so the Powerwall can stay in Time-Based Control. It skips unchanged rates, refuses a forecast with more than 10 of 48 half hours missing, and has a dry run.
- **`set_tariff`:** new `read_back` (`full`, the default; `once`, one read after 15 seconds, for scheduled writes; `none`) and `only_if_changed` (skip when these are the rates last sent or the ones Tesla shows; the dry run says so as `unchanged`).
- **Tariff read-back:** a new write no longer postpones the check of an earlier one Tesla doesn't show yet, and no longer delays the 6-hourly tariff read. Tesla showing an earlier write counts as catching up; the repair comes only for a write still not shown 35 minutes after it was sent.
- **Diagnostics:** an option (off by default) adds the gateway's own configuration to diagnostics downloads, with serial numbers, location, names and credentials removed. Diagnostics also include the Tesla tariff when the Tesla tariff option is on.
- **Today's energy:** six new sensors (solar, home, grid imported and exported, battery charged and discharged) that reset at local midnight, like Tesla Fleet's daily sensors.
- **Grid counter check:** a diagnostic sensor that says whether today's grid import and export counters agree with the grid power readings, so you know when to trust them.

## 2.4.4

- **Battery dispatch:** a stop (target reached, `resume_battery_operation` or unloading) could reach the gateway before a renewal already on its way, so the Powerwall kept charging or discharging for up to 5 minutes past the target, ignoring `min_soc`. Dispatch commands now reach the gateway in order.
- **`set_tariff`** no longer refuses a tariff with an empty season written as `{}`, a shape Tesla accepts. The dry run still warns that an empty season is inactive.
- **Discovery:** a Powerwall set up over its Wi-Fi hotspot is no longer offered as a new device when the gateway shows up on the home network. Its stored address is left alone.
- **`set_tariff` read-back** no longer logs in or renews the Owner API token on Home Assistant's event loop, where it could block Home Assistant while waiting on the network.
- **Grid outages:** an outage across a month end counts in both months, each with its own time up to or from local midnight. Before, the new month missed the outage and got all its time.

## 2.4.3

- **`set_tariff` through Tesla Fleet / Teslemetry** sent the tariff wrapped twice (`tariff_content_v2` inside `tariff_content_v2`). It now sends it once, and never sends an empty tariff. The Owner API path was not affected.
- **Tesla tariff sensor:** fields Tesla leaves out of a tariff now count as 0, as Tesla means them. A period ending on Monday no longer matches the rest of the week, and an empty season is no longer active all year.
- **Read-back after `set_tariff`:** Tesla is given about 25 seconds to show the new tariff, and rates are compared the way Tesla stores them, so it no longer raises false repairs. On the Owner API, a write Tesla doesn't show yet is reported as `pending` and checked again in 35 minutes. The response has a new `status`: `confirmed`, `pending` or `mismatch`.
- **`set_tariff` dry run** lists what Tesla would change or leave unpriced (`warnings`). Only `tariff_content_v2` can be sent.
- **`import_battery_history`:** its description now suggests a backup first.

## 2.4.2

- **charge_to / discharge_to** stop on the reading that reaches the target, instead of at the next 60-second renewal.
- The hourly restore of a dropped export rule or grid-charging setting is logged at info level; a warning only when the restore fails.
- **Backup check failed** (shown for a few minutes most days when the battery fills, and after restarts) only becomes a Problem and repair after 30 minutes; it still shows in the alerts meanwhile.
- **Tesla tariff (cloud, optional, off by default):** a sensor with the tariff Tesla uses for Time-Based Control (current period and rates), and `get_tariff` / `set_tariff` actions (dry run by default, rates read back after a write). Needs a cloud backup.
- **`import_battery_history`:** one-off copy of Tesla Fleet or Teslemetry's earlier battery charged/discharged history into the battery energy statistics, joined seamlessly (dry run by default).

## 2.4.1

- Renamed to **Tesla Powerwall TEDAPI** (HACS, the integration list, setup and notices). The device keeps its name, so entity names and ids don't change.
- Tests for failure paths (gateway reads failing one by one, a restore that fails, unreadable backup events, signed-only commands on a Wi-Fi entry). Coverage 99 %; CI now fails below 99 %.

## 2.4.0

- **Warranty warning** on battery dispatch (README Safety, and the descriptions of `dispatch_battery_power`, `charge_to` and `discharge_to`): Tesla's warranty may cover unlimited cycles only for self-consumption, time-based control and backup.
- A dispatch session logs one warning when it starts. pypowerwall's warning for every accepted command (each renewal, every minute) is dropped.
- pypowerwall **0.23.1** (`>=0.23.1,<0.24`): a reconnect that fails keeps the working client, and the battery level no longer goes below 0 % under the reserve.
- Setup: the Powerwall 3 confirmation uses the **On/Off switch (left side)**.
- **Grid outage tracking**: **Last grid outage** (with `ongoing` and `ended`), **Last grid outage duration**, **Grid outages this month** and **Grid outage time this month** (reset monthly, kept across restarts), and a `tesla_tedapi_grid_outage` event when an outage starts or ends. Off-grid runs started here and an unreachable gateway are not outages.
- **Firmware updates**: a `tesla_tedapi_firmware_updated` event and log line when the gateway reports a new version, and **Firmware version** keeps `previous_version` and `updated_at`. On a signed connection, the first reading on the new firmware checks signed access; if it stopped working, a repair says so (and clears when it works again).
- **Logbook** entries for firmware updates, grid outages, and the end of dispatch sessions and off-grid runs.
- **Battery health per pack.** A new per-pack **health** sensor (capacity against the rated 13.5 kWh, like **Battery health**; a new pack reads above 100 %), with the warranty level (70 % of 13.5 kWh) as an attribute. **Battery health** adds `warranty_kwh` and `lifetime_discharged_kwh`. On a Powerwall 3 (pypowerwall 0.23+), per-pack **lifetime discharge** and **cycles** (lifetime discharge ÷ 13.5 kWh, with the battery's own full-cycle and over-discharge counts as attributes).
- **Experimental: On-grid solar curtailment** switch (signed connection only, disabled by default): reads and writes Tesla's `on_grid_solar_curtailment_enabled` flag in the gateway's config. Its exact effect isn't known, and it's not tested on a real Powerwall. README: negative feed-in prices with built-in solar are handled by setting export to *never*.
- **Blueprints** (README → Blueprints, one-click import): stop exporting at negative feed-in prices, charge when import is cheap, export on a price spike, time-of-use charge and discharge, and a grid outage alert. They take any price sensor and change the Powerwall only through this integration.
- Project: `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1), `SECURITY.md`, a pull request template and a feature request form.
- **Cloud changes are read back.** A setting changed through a cloud backup is logged as sent, then checked against the readings for up to 5 minutes. If the Powerwall reports something else, a repair says so. When Tesla's cloud caps the backup reserve at 80 %, the repair suggests a max backup or a local write.
- **`tesla_tedapi.charge_to`** and **`tesla_tedapi.discharge_to`** actions (signed connection): charge or discharge at a set power until the battery reaches a target level, or for at most a time limit. They run as a dispatch session, end with the new reason `target_reached`, and are refused when the battery is already at the target. **Dispatch active** shows the `target_soc`.

## 2.3.1

- **`tesla_tedapi.go_off_grid`** and **`tesla_tedapi.reconnect_grid`** actions (signed connection): disconnect the house from the grid and reconnect it, the same command as *Go off-grid* in the Tesla app (Tesla's `setIslandMode`, through pypowerwall).
- Going off-grid needs `confirm: true`. It is refused unless the Powerwall is on the grid and the battery is above the reconnect level (`min_soc`, default the backup reserve).
- Each command is checked against the gateway's grid status for up to 90 seconds. A go off-grid that isn't confirmed is taken back, so the contactor can't open later on.
- An off-grid run reconnects at the end of `duration_minutes` or when the battery falls to `min_soc`. The run is saved and watched again after a restart or reload. A failed automatic reconnect is retried every minute and raises a repair.
- New event `tesla_tedapi_off_grid_ended` (`reason`: `completed`, `min_soc`, `requested`, `reconnected_elsewhere`). **Grid connected** shows the run in its attributes.
- Texts in all eight languages.
- **Register the key through Tesla Fleet or Teslemetry**, in setup and with **Configure → Register a new signed key**.
- The Owner API access token is renewed when it has less than 75 minutes left, at the next cloud read (at least hourly). Before, it ran out every 8 hours and the next call got HTTP 401, which pypowerwall logged while it refreshed and retried.

## 2.3.0

- **Two cloud backups.** Besides a Tesla account linked here (Owner API), the cloud backup can now use Home Assistant's **Tesla Fleet** or **Teslemetry** integration (official Fleet API). **Configure → Cloud backup** chooses *None*, *Owner API*, *Tesla Fleet (or Teslemetry)*, or both in either order. Without a choice, a linked account stays the backup, as before.
- The Tesla Fleet backup reads the site data that integration already fetches every minute, so it adds no Tesla calls and never holds up local readings. Changes go through its API object, which then refreshes. Its token is never refreshed here, so it stays signed in.
- With two backups, settings are read from the first that answers and a change goes to the first that accepts it. A change Tesla doesn't answer in time is not sent to the other backup too. The setting entities have a new `cloud_backend` attribute.
- Each backup has its own check, cache, failure count and repair. **Setup health** lists them under `cloud_backends` and shows *Needs attention* only when none can change settings. New repairs: *Tesla Fleet cloud backup is not working* and *Tesla Fleet cloud backup can't change settings* (sign-in without `energy_cmds`).
- Tesla Fleet still loading after a restart counts as *starting* for up to 10 minutes. A disabled Tesla Fleet entry, or one that keeps failing, counts as not working.
- The Tesla Fleet site is matched to this Powerwall by the site id, gateway and battery serials; a site with another Powerwall is never used, and Tesla Fleet is only offered when a site matches.
- The Owner API export rule is read from the site's own setting. pypowerwall reported "never" whenever the site has `non_export_configured`, which stays set on sites that do export with "battery_ok".
- Linking or unlinking a Tesla account keeps a Tesla Fleet backup that was chosen.
- The `fleet_backup` option left by a 2.2.1 test build is removed when the entry is updated.
- **Backup event** binary sensor (signed connection): on while the Powerwall runs a backup event, whether a max backup or one Tesla's Storm Watch scheduled, with its kind, start and end. Read locally from the gateway.
- **`tesla_tedapi.start_max_backup` / `cancel_max_backup`** actions (signed connection): charge to full and hold for a set time, locally, the same command Storm Watch uses.
- **Storm Watch** switch and **Storm Watch active** binary sensor, through the cloud backup (Tesla Fleet data, or the Owner API every 30 minutes), on sites Tesla reports as Storm Watch capable.
- **Grid services active** binary sensor and **Off-grid vehicle charging reserve** number, through the cloud backup, only on sites that use them.
- **Grid connected** binary sensor: on while on the grid, off during an outage, *Go off-grid* or while syncing back. Read locally.
- **Grid import / export power** and **Battery charge / discharge power** sensors: the signed power readings split by direction, never negative.
- **Fan speed** sensors (diagnostic): the Powerwall 3 inverter's two fans (with drive duty), or each Powerwall 2's fan (with target speed), from the readings already fetched.
- **Help text** under the setup fields: gateway address and password, key file, sign-in token or callback address, energy site, and the reconfigure fields.
- **Clearer failures.** A failed key registration now says why: Tesla refused the sign-in token, the energy site is wrong, or Tesla can't reach the Powerwall, each with what to do (anything else lists all three). Connection, key, account and action errors also say what to check.
- **Translations:** German, French, Dutch, Spanish, Italian, Polish and Brazilian Portuguese.
- When the gateway can't be reached but the cloud backup keeps the settings working, this is logged once as a warning, and once more when the gateway answers again (it was only a debug message).
- Setting, dispatch and max backup errors are translated, and say what to check. A change that the Powerwall and the cloud backup both refuse logs each reason.
- `PARALLEL_UPDATES` is set on every platform: setting changes go one at a time.
- **Tesla sign-in link stays put** unless a code from it reached Tesla. A paste from an older link, a mistyped address or a refused refresh token no longer replaces the link, so a sign-in tab that is still open keeps working. New messages say which case it was: a callback that isn't from the current link, or a refresh token Tesla rejected.
- **Tesla sign-in link** now includes `locale=en` and `prompt=login`, like the Tesla app's own sign-in. With `prompt=login` Tesla always shows its sign-in form instead of reusing a browser session; codes from links without it were refused by the Owner API (HTTP 403) in testing, while the same steps with it worked.
- **Tesla account sign-in works again from Home Assistant.** Tesla fingerprints the TLS handshake that mints a token, and tokens minted with pypowerwall's TLS 1.3 handshake in Home Assistant's runtime were refused by the Owner API (HTTP 403), for both pasted refresh tokens and browser sign-ins. The integration now caps pypowerwall's Tesla connections at TLS 1.2 (HTTP/2 stays), as the Tesla Custom integration does (alandtse/tesla #1202): sign-in, token refresh, the Owner API calls and the Owner API cloud backup.
- Linking a Tesla account (or unlinking it) now sets up the Owner API backup straight away. The account and the new cloud backup choice were saved in two steps, and the reload after the first one kept the old choice until the next reload.
- **Unlink a cloud backup** (Configure): choose which backup to stop using. *Owner API* removes the Tesla account linked here; *Tesla Fleet* only stops this integration using it (the Tesla Fleet or Teslemetry integration is left as it is). The menu offers it whenever a backup is in use, next to *Link a Tesla account* when no account is linked.
- The sign-in screens, errors and README no longer say browser sign-ins are blocked: the browser sign-in and a refresh token both work again, in all eight languages.
- `quality_scale.yaml` records each rule of Home Assistant's integration quality scale: Bronze to Gold done, except dependency transparency (pypowerwall's PyPI releases), and Platinum still to do.
- README: new sections *Data updates*, *Use cases*, *Known limitations* and *Removing*, and a troubleshooting row for the backup reserve that Tesla's cloud caps at 80 %.
- Tests: the config flow, the gateway login and the Tesla account helpers are fully covered (96 % overall), including the Tesla Fleet fallback for every setting.

## 2.2.1

- The Powerwall also drops its **grid charging** setting about once an hour, and grid charging then turns on by itself (seen on a Powerwall 3 right after it was switched off). Like the export rule, the setting you chose is now shown and written back over a signed connection. The Grid charging switch has the same `missing_on_powerwall`, `restored_count` and `last_restored` attributes as the export select. The existing restore option covers both.
- The Tesla cloud backup is checked with a real read about once an hour (sooner after a failure) instead of only when it is needed. This keeps the sign-in refreshed, and **Setup health** shows `degraded` as soon as the backup stops working rather than when the local connection is already down. New `cloud_last_ok` attribute.
- **Tesla sign-in with a refresh token.** The Tesla Owner API now answers *403 Forbidden* to tokens from a sign-in in a normal browser (the pasted callback address), while tokens from app-style sign-ins keep working. Every sign-in screen (setup, *Link a Tesla account*, the sign-in repair) also accepts a refresh token from an app-style sign-in such as *Auth app for Tesla*, which the Owner API still accepts. A sign-in that Tesla refuses (HTTP 403) now says so and points to this, instead of "Tesla did not accept that code".
- Failed cloud reads are cached for 5 minutes, and once the sign-in repair is up only the hourly check tries again (each failed attempt was retried every poll).
- README: new section *Getting a Tesla refresh token* (token apps for iOS, Android and desktop, how to paste the token, why each integration needs its own), why registering a key still needs a Tesla account, and how to register through the Fleet API with `pypowerwall register` when you have a developer app.
- A cloud read that logs in but returns nothing (for example a refreshed token the Tesla API rejects) now counts as a failure, so the sign-in repair appears after three failed checks.

## 2.2.0

Fixes
- Signed (v1r) setup no longer fails with a misleading "key not accepted" when the gateway password is left empty: the password is now required (pypowerwall logs in with its last 5 characters) and checked first, with its own error.
- Solar input sensors read the field names pypowerwall actually produces (`PVAC_PVMeasured*_A..F`), so they now appear on Powerwall 3 with DC solar. They are named **Solar input A–F** power / voltage / current.
- The cloud backup uses this entry's energy site instead of the shared `.pypowerwall.site` file (several Powerwalls on one account).
- The **Alert** event entity follows the integration's availability.
- Battery packs and solar inputs are added when they first appear (also after starting with the gateway unreachable, or after adding an expansion pack).

Grid export setting
- The Powerwall sometimes drops its export rule from its own settings while the cloud keeps it (seen hourly on a Powerwall 3). The select now shows the rule you set instead of pypowerwall's "battery_ok" guess, and over a signed connection the rule is written back. New attributes `missing_on_powerwall`, `restored_count`, `last_restored`; option to turn it off.

Alerts
- Status alerts (such as *Export limited*) no longer create Alert events by default; an option brings them back.
- Alert start times are kept across restarts.
- The Problem delay is an option (default 10 minutes).

Setup
- The wizard finds the gateway: network scan, or DHCP discovery (`teslapw_*` and Tesla gateway part numbers).
- When the router gives a known gateway a new address, the entry follows it (the gateway is identified by logging in and reading its DIN).
- Gateway address and password come first and are checked straight away.
- Key confirmation is detected automatically (checked every 10 seconds, re-registered once if the window closes).
- An existing key is uploaded instead of typing a path, checked and stored with owner-only permissions.
- Reauthentication when the gateway keeps refusing the password or the key; settings keep working through the cloud meanwhile.
- A fixable repair to sign in to Tesla again when the cloud backup stops working.
- Options: link or unlink a Tesla account after setup; export restore; status alert events; Problem delay; dispatch floor and power cap.
- New **Setup health** sensor.

Other
- Cloud reads of settings are cached for 5 minutes (Owner API rate limits).
- A discharge dispatch without `min_soc` now stops at the backup reserve (option, on by default). Pass `min_soc` to go lower.
- pypowerwall is capped below 0.23 (tested with 0.22.x).

## 2.1.0

- Powerwall alerts are now explained: each known code has a plain-language description and a severity (status, notice, warning, fault).
- New **Alert level** sensor (OK / Notice / Warning / Fault) and **Active alerts** sensor (short readable list), so the device page shows what is active without opening attributes.
- New **Problem** binary sensor: on when a warning or fault has lasted 10 minutes or more.
- New **Alert** event entity: every alert raised or cleared appears in the device's activity log and the logbook, and can trigger automations.
- Lasting warnings and faults appear under **Settings → Repairs** and disappear when they clear.
- The **Alerts** sensor has a new `details` attribute listing each alert's severity, description, start time and source.

## 2.0.1

- Firmware version sensor shows just the version (for example `26.34.1`); the gateway's build hash moves to the `build` attribute.
- Tests wait for background timer tasks on current Home Assistant; CI actions updated to Node 24 releases.

## 2.0.0

First public release.

- Setup wizard: Tesla sign-in, RSA key registration and physical confirmation from Home Assistant; existing keys and Wi-Fi password setups also supported.
- Signed (v1r) local connection on the home network, with the Powerwall hotspot as an optional fallback.
- Settings (operation mode, backup reserve, grid charging, grid export) written locally, with the Tesla cloud as an optional backup.
- Managed battery dispatch sessions: renewed in 5-minute steps, `min_soc` / `max_soc` limits, `Dispatch active` binary sensor and `tesla_tedapi_dispatch_ended` event.
- New `Battery level` sensor on the Tesla app scale.
- Translated entity names and select options, icons, diagnostics, options flow (polling interval), reconfigure flow.
- Select options are now keys (`self_consumption`, `backup`, `autonomous`; `battery_ok`, `pv_only`, `never`) instead of display labels. Update automations that set or compare them.
