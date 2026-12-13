# Entities

All entities belong to one device per gateway, **Powerwall TEDAPI**. Entity IDs below assume the default name with no area; see [conventions](README.md#conventions-in-these-pages) if yours differ.

**Which entities you get depends on your setup:**

| Marker | Meaning |
|---|---|
| 🔑 | Signed connection only. |
| ⚙️ | Needs a signed connection **or** a [cloud backup](cloud-backup.md). |
| ☁️ | Needs a cloud backup, and only appears when Tesla reports your site uses the feature. |
| 🔍 | Created only when the gateway reports it (model and firmware dependent). Added by itself when it first appears, also later. |
| 🚫 | Disabled by default: enable it on the entity's settings page. |
| 🩺 | Diagnostic: shown in the device page's *Diagnostic* section. |

**When the gateway can't be reached,** readings show *unavailable* (never stale values); with the **Cloud readings while the gateway is unreachable** option, power, battery level, **Battery energy remaining** and **Battery full capacity** come from the cloud backup instead (attribute `source: cloud`, and `last_updated` for when the cloud took the reading). [Grid status and Grid connected](cloud-backup.md#how-it-behaves) can also use a recent cloud reading. Settings stay usable through the cloud backup if you have one. Outage history and **Setup health** stay available, and **Connection path** says how readings arrive, also when none do.

**Cloud only** ([no local connection](setup.md#d-cloud-only-no-local-connection)): the entry has the [power](#power) sensors, **Battery level**, **Battery energy remaining**, **Battery full capacity**, **Grid status**, **Grid connected**, **Setup health**, the settings (⚙️), the cloud backup's entities (☁️), the Tesla tariff and Wall Connectors. The readings carry `source: cloud`, and the grid status is *Up* or *Down* only. Nothing else on this page is created.

**Signed connection without the customer login** ([Which password?](setup.md#which-password)): the gateway gives its energy counters only with the login, so these aren't created: the [lifetime](#lifetime-for-the-energy-dashboard) and [today](#today) energy sensors, the two *(net)* battery sensors, **Grid counter check**, **Own use energy** and **Battery round-trip efficiency**. Everything else is.

- [Power](#power)
- [Battery](#battery)
- [Energy](#energy)
- [Energy flows](#energy-flows)
- [Grid](#grid)
- [Phases and meters](#phases-and-meters)
- [Settings](#settings)
- [Backup, dispatch and cloud states](#backup-dispatch-and-cloud-states)
- [Buttons](#buttons)
- [Alerts](#alerts)
- [Wall Connector](#wall-connector)
- [Tesla tariff](#tesla-tariff)
- [Hardware](#hardware)
- [Network, site limits and keys](#network-site-limits-and-keys)
- [Setup and connection](#setup-and-connection)

## Power

Signs follow Home Assistant's convention: **battery + discharging / − charging; grid + importing / − exporting.** A reading the gateway's meters didn't give shows *unknown* rather than 0 W.

| Entity | Entity ID | Unit | Notes |
|---|---|---|---|
| Solar power | `sensor.powerwall_tedapi_solar_power` | W | |
| Battery power | `sensor.powerwall_tedapi_battery_power` | W | + discharging, − charging. |
| Grid power | `sensor.powerwall_tedapi_grid_power` | W | + importing, − exporting. |
| Home power | `sensor.powerwall_tedapi_home_power` | W | Never below 0. |
| Grid import power | `sensor.powerwall_tedapi_grid_import_power` | W | Never negative: 0 while exporting. |
| Grid export power | `sensor.powerwall_tedapi_grid_export_power` | W | Never negative: 0 while importing. |
| Battery discharge power | `sensor.powerwall_tedapi_battery_discharge_power` | W | Never negative: 0 while charging. |
| Battery charge power | `sensor.powerwall_tedapi_battery_charge_power` | W | Never negative: 0 while discharging. |
| Solar input *A–F* power 🔍 | `sensor.powerwall_tedapi_solar_input_a_power` … | W | Powerwall 3 built-in inverter, one per input in use (one that has produced 20 W or more). Attribute `state` (the input's state). With solar on its own inverter they aren't created: an input counts as in use from 20 W, 60 V or an active state. An input in use keeps its sensors after a restart at night (0 W until morning). With several inverters, later ones are numbered (`2A`). |
| Solar input *A–F* voltage / current 🔍🚫 | `…_solar_input_a_voltage`, `…_solar_input_a_current` | V, A | Same inputs. |

## Battery

| Entity | Entity ID | Unit | Notes |
|---|---|---|---|
| **Battery level** | `sensor.powerwall_tedapi_battery_level` | % | **Same scale as the Tesla app.** Use this one in automations; dispatch limits use it too. |
| Battery state of energy 🩺 | `sensor.powerwall_tedapi_battery_state_of_energy` | % | The gateway's raw value, about 2–4 points higher than the app (the app hides the bottom 5 %: app = (raw − 5) ÷ 0.95). |
| Battery energy remaining | `sensor.powerwall_tedapi_battery_energy_remaining` | kWh | Includes the bottom 5 % of the battery that the Tesla app hides, as **Battery full capacity** does. Attribute: `usable_kwh`, the energy above the app's 0 %. |
| Battery full capacity 🩺 | `sensor.powerwall_tedapi_battery_full_capacity` | kWh | Attributes: each pack's `serial` and `full_kwh`. |
| Backup time remaining | `sensor.powerwall_tedapi_backup_time_remaining` | h | How long the usable energy (above the app's 0 %) lasts at the current home load. The Powerwall stops there in an outage too; the backup reserve doesn't apply then. |
| Battery round-trip efficiency 🩺 | `sensor.powerwall_tedapi_battery_round_trip_efficiency` | % | Lifetime energy out of the battery ÷ lifetime energy in (the gateway's counters). Measured at the battery, so conversion losses aren't included: the round trip seen from the grid is lower. Unknown below 50 kWh charged, and above 100 % (the counters then don't cover the same energy). Attributes: `charged_kwh` and `discharged_kwh` (the lifetime counters it divides), `basis` (`battery_side_lifetime`), `min_charged_kwh` and `unknown_reason` (`not_enough_history`, `counters_disagree` or `no_counters` when it's unknown). |
| Battery capacity trend 🩺 | `sensor.powerwall_tedapi_battery_capacity_trend` | %/y | How fast the full capacity changes, in % of the rated 13.5 kWh per year (negative while it falls): a straight line through one sample a day of the full capacity per pack. *Unknown* until there are 30 samples over 90 days. Starts over when a pack is added or removed (a new pack count that lasts into the next day). The gateway's capacity estimate moves with the seasons, so read it over a year or more. Attributes: `kwh_per_year`, `fit_kwh`, `samples`, `days`. |
| Battery warranty level date (estimate) 🩺 | `sensor.powerwall_tedapi_battery_warranty_level_date_estimate` | | When that line reaches the warranty level (70 % of 13.5 kWh). *Unknown* while the trend is flat or rising. An extrapolation, not a prediction. |
| Battery health 🩺 | `sensor.powerwall_tedapi_battery_health` | % | The packs' full capacity ÷ (13.5 kWh × packs). While a follower Powerwall 3 is missing from the readings: the system's full capacity ÷ (13.5 kWh × every pack in the gateway's configuration), so it still covers the whole system. A new battery reads above 100 %. Attributes: `nominal_kwh_per_pack`, `packs` (in the system), `packs_read` (in the readings), `warranty_kwh` (70 % of 13.5 kWh per pack), `lifetime_discharged_kwh` (of the packs read). |

### Per battery pack 🔍

One set per Powerwall and expansion pack, named after the pack (*Powerwall 3*, *Expansion Pack*, or *Battery 1234*). With more than one of a model, the further ones are numbered (*Powerwall 3 (2)*, *Expansion Pack (2)*): the leader's first, and a pack keeps its name. With [One device per Powerwall](setup.md#one-device-per-powerwall) they're on each unit's own device instead, named *Battery capacity*, *Battery health* and so on, together with that unit's fans, solar inputs and inverter temperatures.

| Entity | Example entity ID | Unit | Notes |
|---|---|---|---|
| *Pack* capacity 🩺 | `sensor.powerwall_tedapi_powerwall_3_capacity` | kWh | Attributes: `remaining_kwh`, `part_number`, `serial`, `role` (`leader`, `follower`, `powerwall` or `expansion`; empty for a pack the gateway's configuration doesn't list) and, for an expansion pack, `powerwall`: the Powerwall it's part of. |
| *Pack* readings 🩺 | `sensor.powerwall_tedapi_powerwall_3_2_readings` | | Follower Powerwall 3s and their expansion packs only: *Read* or *Not read*. A follower is listed from the gateway's configuration, so it has its name, and its device with One device per Powerwall, before it's first read. Attributes: `role`, `part_number`. |
| *Pack* temperature 🩺 | `sensor.powerwall_tedapi_powerwall_3_temperature` | °C | Powerwall 3: the hottest cell reading. Powerwall 2: its thermal controller's reading. Attributes: `temp_min`, `shunt_temp`, `serial`. |
| *Pack* inverter heatsink temperature 🩺 | `sensor.powerwall_tedapi_battery_1234_inverter_heatsink_temperature` | °C | Powerwall 2: its inverter's heatsink, created once the gateway reports it. |
| *Pack* health 🩺 | `sensor.powerwall_tedapi_powerwall_3_health` | % | Capacity ÷ 13.5 kWh. Attributes: `nominal_kwh`, `warranty_kwh`. |
| *Pack* lifetime discharge 🩺 | `sensor.powerwall_tedapi_powerwall_3_lifetime_discharge` | kWh | Powerwall 3. |
| *Pack* cycles 🩺 | `sensor.powerwall_tedapi_powerwall_3_cycles` | | Powerwall 3. Equivalent full cycles: lifetime discharge ÷ 13.5 kWh. Attributes: `bms_full_cycles` and `over_discharges` (the battery's own counters). |

### Powerwall 2 electrical diagnostics

One set per Powerwall 2, when the gateway reports the corresponding values. These read-only diagnostic sensors use the existing vitals reading, matched by part and serial. They are placed on the individual battery device when that option is enabled. Missing readings are not treated as zero.

| Sensor | Unit | Meaning |
|---|---|---|
| Inverter power | W | Signed AC inverter power; positive for discharge, negative for charge. |
| Inverter charging / discharging power | W | Nonnegative directional values derived from inverter power. |
| Inverter L1 / L2 voltage | V | Individual line-to-neutral readings. |
| Inverter line-to-line voltage | V | Reported inverter output voltage. |
| Inverter frequency | Hz | Reported inverter output frequency. |
| Nominal inverter power | W | Internal reported nominal power, not a continuous output rating. |
| Available charging / discharging power | W | Internal pack power limits, not necessarily permitted continuous AC power. |
| Power limiting reason | — | Raw inverter power-limiter state. |

## Energy

### Lifetime (for the Energy dashboard)

`total_increasing` counters from the gateway's meters, in kWh. These are the ones to use in the [Energy dashboard](energy-dashboard.md).

| Entity | Entity ID |
|---|---|
| Grid energy imported | `sensor.powerwall_tedapi_grid_energy_imported` |
| Grid energy exported | `sensor.powerwall_tedapi_grid_energy_exported` |
| Battery energy charged | `sensor.powerwall_tedapi_battery_energy_charged` |
| Battery energy discharged | `sensor.powerwall_tedapi_battery_energy_discharged` |
| Battery energy charged (net) | `sensor.powerwall_tedapi_battery_energy_charged_net` |
| Battery energy discharged (net) | `sensor.powerwall_tedapi_battery_energy_discharged_net` |
| Solar energy produced | `sensor.powerwall_tedapi_solar_energy_produced` |
| Home energy consumed | `sensor.powerwall_tedapi_home_energy_consumed` |

The **(net)** pair is the battery counters as the Tesla app counts them: charged and discharged are netted in 5-minute windows, so energy the gateway counts both ways at once is left out. They start from the gateway's counters and are kept across restarts. The Energy dashboard guide recommends them for the battery.

A reading that is missing or zero is ignored, and so is a reading lower than the last one, so a glitch never looks like a meter reset in your statistics. Only a reading below 90 % of the last one that stays for 10 readings in a row is taken as a real counter reset (for example a replaced gateway); after a smaller dip the sensor keeps its last value until the counter passes it.

### Today

The same six values for **today**, resetting at local midnight (like Tesla Fleet's daily sensors). Disabled by default (🚫), as the Energy dashboard gives the same daily totals: `sensor.powerwall_tedapi_grid_energy_imported_today`, `…_grid_energy_exported_today`, `…_battery_energy_charged_today`, `…_battery_energy_discharged_today`, `…_solar_energy_produced_today`, `…_home_energy_consumed_today`.

They're meant for cards and automations. For the Energy dashboard, use the lifetime sensors.

| Entity | Entity ID | Notes |
|---|---|---|
| Grid counter check 🩺 | `sensor.powerwall_tedapi_grid_counter_check` | Whether today's grid import and export counters agree with the grid power readings: *OK*, *Counters differ* (more than 10 % and 0.5 kWh apart) or *Not enough data yet* (state `collecting`; needs an hour of readings and 0.5 kWh, so every day starts with it). With more than one grid phase the net (import minus export) is compared. Attributes: `counter_import_kwh`, `counter_export_kwh`, `power_import_kwh`, `power_export_kwh`, `import_difference_pct`, `export_difference_pct`, `net_difference_kwh`, `cross_phase_kwh` (imported on one phase while another exported), `grid_phases`, `covered_minutes`, `gaps`. |

### Energy flows

Where the energy went, in kWh (`total_increasing`). The gateway meters four things (solar, battery, grid, home), not the flows between them, so these are **attributed** from the power readings:

- **Solar** charges the battery first (as Tesla's own counters do), then feeds the home, then the grid.
- **The battery** feeds what the home still needs, then the grid.
- **The grid** feeds the rest.

So while the home draws from the grid and the battery charges at the same time (for example Time-Based Control storing solar off-peak, or grid charging with the sun up), solar counts as going into the battery and the grid as running the home.

They start counting when the sensors are first created, and need no cloud. Time the gateway couldn't be read (more than 5 minutes between readings, or 2½ polls with a longer polling interval, also a Home Assistant restart) is filled in at the next full reading from the gateway's lifetime counters, split the same way and never more than the counters show; gaps over 24 hours aren't, and nothing is filled on a signed connection without the customer login (it has no counters).

| Entity | Entity ID |
|---|---|
| Solar to home energy | `sensor.powerwall_tedapi_solar_to_home_energy` |
| Solar to battery energy | `sensor.powerwall_tedapi_solar_to_battery_energy` |
| Solar to grid energy | `sensor.powerwall_tedapi_solar_to_grid_energy` |
| Battery to home energy | `sensor.powerwall_tedapi_battery_to_home_energy` |
| Battery to grid energy | `sensor.powerwall_tedapi_battery_to_grid_energy` |
| Grid to home energy | `sensor.powerwall_tedapi_grid_to_home_energy` |
| Grid to battery energy | `sensor.powerwall_tedapi_grid_to_battery_energy` |
| Own use energy | `sensor.powerwall_tedapi_own_use_energy` |

With **Fast polling interval for power** set they follow quick changes more closely.

**Own use energy** is what the Powerwall used itself (conversion and standby): **Home energy consumed** less the three flows into the home, counted from when the sensor is first created. Derived, not measured; time the gateway couldn't be read adds nothing to it. See [a chart](dashboards.md#what-the-powerwall-uses-itself).

The flows are the energy delivered at the gateway. **Home energy consumed** and the battery counters also include the Powerwall's own conversion and standby use (typically 80–220 W, more while the battery charges or discharges hard), so the flows add up to a little less.

## Grid

| Entity | Entity ID | Notes |
|---|---|---|
| **Grid connected** | `binary_sensor.powerwall_tedapi_grid_connected` | On while the Powerwall is on the grid. Off during an outage, *Go off-grid*, and while it syncs to reconnect. Attribute `grid_status`: `UP`, `DOWN` or `SYNCING`. From a [cloud reading](cloud-backup.md#how-it-behaves): `source: cloud` and `last_updated` (when the cloud took it). With a signed connection it also shows an [off-grid run](actions.md#tesla_tedapigo_off_grid) started here: `off_grid_run`, `off_grid_since`, `reconnect_at`, `reconnect_below`, `curtailment` (a run started to limit solar), `last_end_reason`. |
| Grid status | `sensor.powerwall_tedapi_grid_status` | `up`, `down` or `syncing` (shown as *Up*, *Down*, *Syncing* in your language). From a [cloud reading](cloud-backup.md#how-it-behaves): attributes `source: cloud` and `last_updated`. |
| Grid frequency 🩺 | `sensor.powerwall_tedapi_grid_frequency` | Hz. |
| Grid voltage 🩺 | `sensor.powerwall_tedapi_grid_voltage` | V. |
| Last grid outage | `sensor.powerwall_tedapi_last_grid_outage` | When the last (or current) outage started. Attributes: `ended`, `ongoing`. |
| Last grid outage duration | `sensor.powerwall_tedapi_last_grid_outage_duration` | Minutes. |
| Grid outages this month | `sensor.powerwall_tedapi_grid_outages_this_month` | Resets at the start of each month. |
| Grid outage time this month | `sensor.powerwall_tedapi_grid_outage_time_this_month` | Minutes, including an outage in progress. |

**Outages** count only what the gateway reports. An off-grid run started here and an unreachable gateway don't count. An outage across a month end counts in both months, each with its own share of the time. Outages are only seen while Home Assistant and your network have power (a UPS helps).

## Phases and meters

Created only for what the gateway reports **and** is in use (🔍): a phase with voltage on it, a current transformer with current through it. Which signals there are depends on the hardware: a Backup Gateway's own meters report them; a Powerwall 3 on its own may report none, and then there are no sensors here. Reports welcome ([hardware report](https://github.com/gouldjames/ha-powerwall-tedapi-fork/issues/new?template=hardware_report.yml)).

| Entity | Example entity ID | Unit | Notes |
|---|---|---|---|
| Grid voltage L*1–3* 🔍🩺 | `sensor.powerwall_tedapi_grid_voltage_l1` | V | Each phase on the grid side of the gateway. |
| Home voltage L*1–3* 🔍🚫🩺 | `sensor.powerwall_tedapi_home_voltage_l1` | V | Each phase on the home side: the same as the grid side except during an outage. |
| Meter *X/Y/Z* CT *A/B/C* power 🔍🚫🩺 | `sensor.powerwall_tedapi_meter_x_ct_a_power` | W | Real power at one current transformer of one of the gateway's meters. The letters are Tesla's: which circuit a meter measures (grid, solar, …) was set at installation. |
| Meter *X/Y/Z* CT *A/B/C* current 🔍🚫🩺 | `…_meter_x_ct_a_current` | A | |
| Meter *X/Y/Z* CT *A/B/C* reactive power 🔍🚫🩺 | `…_meter_x_ct_a_reactive_power` | var | |

## Settings

These need a signed connection or a cloud backup ⚙️. Their `source` attribute says whether the value came from the gateway (`local`), the cloud (`cloud`) or both (`mixed`), and `cloud_backend` says which cloud backup answered.

| Entity | Entity ID | Values |
|---|---|---|
| **Operation mode** ⚙️ | `select.powerwall_tedapi_operation_mode` | `self_consumption` (*Self-Powered*), `backup` (*Backup only*), `autonomous` (*Time-Based Control*). |
| **Grid export mode** ⚙️ | `select.powerwall_tedapi_grid_export_mode` | `battery_ok` (*Battery & Solar*), `pv_only` (*Solar only*), `never` (*Disabled*). |
| **Backup reserve** ⚙️ | `number.powerwall_tedapi_backup_reserve` | 0–100 %, Tesla app scale. Through the cloud, Tesla caps it at 80 %. |
| **Grid charging** ⚙️ | `switch.powerwall_tedapi_grid_charging` | Allow charging from the grid. |
| On-grid solar curtailment (experimental) 🔑🚫 | `switch.powerwall_tedapi_on_grid_solar_curtailment_experimental` | Tesla's `on_grid_solar_curtailment_enabled` flag in the gateway's configuration; its exact effect isn't known. Not tested on a real Powerwall: enable it only to experiment, and watch the solar output. |
| **Storm Watch** ☁️ | `switch.powerwall_tedapi_storm_watch` | Tesla's Storm Watch service. |
| Off-grid vehicle charging reserve ☁️ | `number.powerwall_tedapi_off_grid_vehicle_charging_reserve` | Battery kept for the house when charging a vehicle during an outage. |

In automations, use the **option keys** (`self_consumption`, `battery_ok`, …), not the translated labels:

```yaml
action: select.select_option
target:
  entity_id: select.powerwall_tedapi_grid_export_mode
data:
  option: never
```

Changing each setting from an automation or script (pick the steps you need):

```yaml
sequence:
  - action: select.select_option            # Operation mode
    target:
      entity_id: select.powerwall_tedapi_operation_mode
    data:
      option: self_consumption               # or backup, autonomous
  - action: number.set_value                 # Backup reserve, %
    target:
      entity_id: number.powerwall_tedapi_backup_reserve
    data:
      value: 30
  - action: switch.turn_on                   # Grid charging (turn_off to stop)
    target:
      entity_id: switch.powerwall_tedapi_grid_charging
  - action: switch.turn_off                  # Storm Watch (cloud backup)
    target:
      entity_id: switch.powerwall_tedapi_storm_watch
  - action: number.set_value                 # Off-grid vehicle charging reserve, % (cloud backup)
    target:
      entity_id: number.powerwall_tedapi_off_grid_vehicle_charging_reserve
    data:
      value: 50
```

The experimental **On-grid solar curtailment** switch works the same way (`switch.turn_on` / `switch.turn_off`) once you enable the entity.

**Grid export mode** and **Grid charging** also have `missing_on_powerwall`, `restored_count` and `last_restored`. See [Dropped settings](dropped-settings.md).

## Backup, dispatch and cloud states

| Entity | Entity ID | Notes |
|---|---|---|
| **Dispatch active** 🔑 | `binary_sensor.powerwall_tedapi_dispatch_active` | On while a [battery dispatch](actions.md#tesla_tedapidispatch_battery_power) started here runs. Attributes: `power_watts`, `started`, `ends`, `min_soc`, `max_soc`, `target_soc` (for `charge_to` / `discharge_to`), `freeze` and `max_power_watts` (for [`freeze_battery`](actions.md#tesla_tedapifreeze_battery)), and `last_end_reason` when idle. |
| **Backup event** 🔑 | `binary_sensor.powerwall_tedapi_backup_event` | On while a backup event runs: a [max backup](actions.md#tesla_tedapistart_max_backup) started here or in the Tesla app, or one Storm Watch scheduled. The Powerwall then charges to full and holds it. Attributes: `kind` (`manual` or the event's name), `start`, `end`; when none is running, the next scheduled one. When the gateway replaces a running event with one of the same kind (for example an updated weather warning), `start` keeps the time it first began. Read every 5 minutes, and at the next poll after **Storm Watch active** changes. |
| Storm Watch active ☁️ | `binary_sensor.powerwall_tedapi_storm_watch_active` | Tesla's Storm Watch is preparing for severe weather. |
| Grid services active ☁️ | `binary_sensor.powerwall_tedapi_grid_services_active` | Tesla reports grid services (for example a virtual power plant) as active on the site. Only on sites enrolled in grid services. |
| Tesla tariff 🩺 | `sensor.powerwall_tedapi_tesla_tariff` | Only with the **Tesla tariff (cloud)** option. See [Tesla tariff](tesla-tariff.md). |

Cloud states come from the cloud backup every 30 minutes. Their `cloud_backend` attribute says which.

## Buttons

Signed connection only 🔑. Each does the same as the matching [action](actions.md), so you can put it on a dashboard without a script. They're unavailable while the gateway can't be reached, because these commands only work locally. An error (for example the Powerwall refusing the command) is shown when you press.

| Entity | Entity ID | Same as |
|---|---|---|
| **Stop battery dispatch** 🔑 | `button.powerwall_tedapi_stop_battery_dispatch` | [`resume_battery_operation`](actions.md#tesla_tedapiresume_battery_operation): ends a dispatch and hands the battery back. Also clears a dispatch left over from before a restart. |
| **Freeze battery (charge only)** / **(discharge only)** 🔑 | `button.powerwall_tedapi_freeze_battery_charge_only`, `…_freeze_battery_discharge_only` | [`freeze_battery`](actions.md#tesla_tedapifreeze_battery) in that direction with the action's defaults, for up to 24 hours. **Stop battery dispatch** ends it. |
| **Start max backup** 🔑 | `button.powerwall_tedapi_start_max_backup` | [`start_max_backup`](actions.md#tesla_tedapistart_max_backup) for 24 hours: charges to full, from the grid if needed, and holds it. **Cancel max backup** ends it sooner; for another length, use the action. |
| **Cancel max backup** 🔑 | `button.powerwall_tedapi_cancel_max_backup` | [`cancel_max_backup`](actions.md#tesla_tedapicancel_max_backup): ends a max backup started here or in the Tesla app. Storm Watch events aren't affected. |
| **Go off-grid** 🔑🚫 | `button.powerwall_tedapi_go_off_grid` | [`go_off_grid`](actions.md#tesla_tedapigo_off_grid) without its `confirm`: **one press disconnects the house from the grid.** It reconnects after 60 minutes, or sooner when the battery falls to 30 % (the backup reserve, if that's higher), and is refused at or below that level. Available only while the Powerwall is on the grid. Disabled by default; read [Safety](safety.md#going-off-grid) before enabling it. For other values, use the action. |
| **Reconnect to the grid** 🔑 | `button.powerwall_tedapi_reconnect_to_the_grid` | [`reconnect_grid`](actions.md#tesla_tedapireconnect_grid): reconnects the house, also after *Go off-grid* in the Tesla app. |
| **Delay battery calibration** 🔑 | `button.powerwall_tedapi_delay_battery_calibration` | [`delay_battery_calibration`](actions.md#tesla_tedapidelay_battery_calibration) for 24 hours. Available only while **Battery calibrating** is on and a delay is left, because a delay can't be taken back. |

Pressing one from an automation or script:

```yaml
action: button.press
target:
  entity_id: button.powerwall_tedapi_stop_battery_dispatch
```

There's no button for a dispatch at a set power or to a level (`charge_to`, `discharge_to`): those need a power and limits, so use the [actions](actions.md). The buttons that start something use fixed values; for others, use the action.

## Alerts

See [Alerts](alerts.md) for what they mean.

| Entity | Entity ID | Notes |
|---|---|---|
| **Problem** | `binary_sensor.powerwall_tedapi_problem` | On when a warning or fault has lasted the problem delay (10 minutes by default). Attributes: `problems` (each with `alert`, `description`, `severity`), `minutes_before_problem`. |
| **Battery calibrating** | `binary_sensor.powerwall_tedapi_battery_calibrating` | On while the gateway lists `BatteryCalibration` or `CalibrationRequested` in **Alerts**. A Powerwall 3 on firmware 26.34.3 lists only `CalibrationRequested`, from the moment the calibration starts, and sometimes still after it ended: this turns off when `BMS_a045_SW_SOC_Change` or `BMS_a023_SW_Assertion` appears after the request. The request stays listed while a calibration postponed in the Tesla app waits, so this is on then too. Attributes: `started`, and when and how the last one ended, `last_ended` and `last_end`: `recalibrated` (`BMS_a045_SW_SOC_Change`), `software_error` (`BMS_a023_SW_Assertion`) or `cleared` (the alert went without either). |
| Alert level 🩺 | `sensor.powerwall_tedapi_alert_level` | *OK*, *Notice*, *Warning* or *Fault*: the most serious active alert. |
| Active alerts 🩺 | `sensor.powerwall_tedapi_active_alerts` | Short readable list, most serious first. Attribute `details`. |
| Alerts 🩺 | `sensor.powerwall_tedapi_alerts` | Number of alerts. Attributes: `alerts` (raw codes), `pack_alerts`, `details` (each with `alert`, `severity`, `description`, `since`, `sources`). A reading that came without alert data (for example while the gateway times out) keeps the last list. |
| Alert | `event.powerwall_tedapi_alert` | Event types `raised` and `cleared`, with `alert`, `severity`, `description`, `sources`. |

## Wall Connector

☁️ From the cloud backup's live status (the gateway doesn't report Wall Connectors), read every minute through Tesla Fleet or Teslemetry and every 5 minutes through the Owner API. One set per Wall Connector, named after the last four characters of its serial number.

| Entity | Example entity ID | Notes |
|---|---|---|
| Wall Connector *1234* power | `sensor.powerwall_tedapi_wall_connector_1234_power` | W. |
| Wall Connector *1234* state 🩺 | `…_wall_connector_1234_state` | Tesla's own state number, as the cloud reports it (not translated into a name). |
| Wall Connector *1234* fault state 🩺🚫 | `…_wall_connector_1234_fault_state` | Tesla's fault state number. |

## Tesla tariff

Only with the **Tesla tariff (cloud)** option. See [Tesla tariff](tesla-tariff.md).

| Entity | Entity ID | Notes |
|---|---|---|
| Tariff buy price | `sensor.powerwall_tedapi_tariff_buy_price` | The tariff's price now, per kWh in Home Assistant's currency. Attributes: `season`, `period`. Usable as the price entity in the Energy dashboard. |
| Tariff sell price | `sensor.powerwall_tedapi_tariff_sell_price` | The feed-in price now. *Unavailable* without a feed-in tariff. |
| Buy tariff | `calendar.powerwall_tedapi_buy_tariff` | The tariff as calendar events: one per stretch with the same period and price (*ON_PEAK: 0.583 EUR/kWh*). Attribute `backend`. |
| Sell tariff | `calendar.powerwall_tedapi_sell_tariff` | The same for feed-in. |

## Hardware

All diagnostic 🩺.

| Entity | Entity ID | Notes |
|---|---|---|
| Inverter ambient temperature | `sensor.powerwall_tedapi_inverter_ambient_temperature` | °C. Powerwall 3 only: created once the gateway reports it. |
| Inverter heatsink temperature | `sensor.powerwall_tedapi_inverter_heatsink_temperature` | °C. Powerwall 3 only. Doesn't change on some firmware. |
| Inverter *2* ambient / heatsink temperature 🔍 | `sensor.powerwall_tedapi_inverter_2_ambient_temperature` | °C. With more than one Powerwall 3: each further Powerwall's inverter, numbered like its fans (*Fan 2A*). The unnumbered sensors above are the leader's. |
| Fan *A*/*B* speed 🔍 | `sensor.powerwall_tedapi_fan_a_speed` | rpm. Powerwall 3: the inverter's two fans, with the drive `duty` (%) as an attribute. With more than one Powerwall 3, *Fan A* and *B* are the leader's, and the next inverters' fans are *Fan 2A*, *Fan 2B* and so on. Powerwall+: one fan per built-in solar inverter (*Fan 1*, *Fan 2*, …), with `target_rpm`. Only on a Powerwall 3 or Powerwall+: a Powerwall 2 without the built-in solar inverter has no fan sensors. |
| Firmware version | `sensor.powerwall_tedapi_firmware_version` | For example `26.34.1`. Attributes: `build`, `previous_version`, `updated_at`. The last two stay empty until the integration has seen a firmware update. |
| Gateway last started | `sensor.powerwall_tedapi_gateway_last_started` | When the gateway last restarted. |

## Network, site limits and keys

Read from the gateway every 5 minutes (the site limits with each full read where the integration reads the gateway's settings). Each entity appears once the gateway first reports it.

| Entity | Entity ID | Notes |
|---|---|---|
| Network connection 🩺🔍 | `sensor.powerwall_tedapi_network_connection` | The interface the gateway uses for its internet connection: *Wi-Fi*, *Ethernet*, *Cellular* or *None*. Attribute `interfaces`: per interface `enabled`, `connected`, `internet`, `tesla` (reaches Tesla's servers), `signal` and `state`. A Powerwall 2 reports this over the Gateway Wi-Fi only: on the signed connection it needs a Wi-Fi fallback address. |
| Wi-Fi signal / Cellular signal 🩺🔍 | `sensor.powerwall_tedapi_wi_fi_signal` | %, as the gateway reports it. |
| Wi-Fi / Ethernet / Cellular internet 🩺🔍 | `binary_sensor.powerwall_tedapi_wi_fi_internet` | On while the gateway reaches the internet over that interface. Attributes: `enabled`, `connected`, `tesla` (reaches Tesla's servers) and `state`. |
| Site import limit / Site export limit 🩺🔍 | `sensor.powerwall_tedapi_site_export_limit` | kW. *Unknown* with `limited: false` when no limit is set. Change them with [`set_site_limit`](actions.md#tesla_tedapiset_site_limit) or the numbers below. |
| Site import limit / Site export limit (numbers) 🔑🔍🚫 | `number.powerwall_tedapi_site_export_limit` | Set a limit in kW (0 to 10,000, in steps of 0.1) from a dashboard or an automation. *Unknown* while no limit is set. A new value is sent at once, without the action's `confirm`: read the [caution](actions.md#tesla_tedapiset_site_limit) before you enable them. To remove a limit, use the action. |
| Registered keys 🩺🔍 | `sensor.powerwall_tedapi_registered_keys` | How many keys are registered with the gateway (the Tesla app, vehicles, this integration), in any state: only verified keys can send commands. Attributes: `states` (how many in each state), `this_key` (the state of this integration's key, signed connection), `keys` (each key's fingerprint start, type, roles, state and when it was added). Remove one with [`remove_registered_key`](actions.md#tesla_tedapiremove_registered_key). |
| Calibration delays left 🔑🩺🔍 | `sensor.powerwall_tedapi_calibration_delays_left` | How many more times the battery calibration can be postponed. Attributes `max_calibration_delays`, `delay_remaining_seconds`. Only where the firmware reports it (a Powerwall 3 on 26.34.3 doesn't). |

## Setup and connection

| Entity | Entity ID | Notes |
|---|---|---|
| **Setup health** 🩺 | `sensor.powerwall_tedapi_setup_health` | *OK* or *Needs attention*. Stays available while the gateway is down. See below. |
| Connection 🩺🚫 | `sensor.powerwall_tedapi_connection` | *Signed (v1r)* or *Wi-Fi password*: the connection actually in use. |
| **Connection path** 🩺 | `sensor.powerwall_tedapi_connection_path` | How the latest reading came: *Signed connection*, *Signed, over the Wi-Fi fallback*, *Wi-Fi password*, *Cloud backup only* or *None*. Stays available when the other entities aren't. While the gateway can't be reached: `last_local_read` (when it last answered) and `last_known_settings` (the settings it last reported, with `read_at`; not recorded). |

**Setup health attributes:**

| Attribute | |
|---|---|
| `checks` | Each check and whether it passes: `password_set` and `signed_connection` (signed setups; no `password_set` without the customer login), `gateway_reachable` (not for cloud only), `energy_counters` (only where the counters are read: not without the customer login, nor for cloud only), `cloud_backup` (when a cloud backup is set up). |
| `problems` | The checks that fail. |
| `wifi_fallback` | Whether a Wi-Fi fallback address is set (signed setups). |
| `wifi_fallback_reachable` | Whether the Wi-Fi fallback address answered at the last check (every 30 minutes); empty until checked or without one. It doesn't turn **Setup health** to *Needs attention*; a repair appears after an hour without an answer, if the address has answered before. |
| `cloud_linked` | Whether a cloud backup is set up. |
| `cloud_backends` | Per backup: `ok`, `starting`, `can_change_settings`, `failures`, `last_ok`. |
| `cloud_token_expires` | When the Owner API access token expires (it's renewed automatically). |
| `cloud_last_ok` | The last successful cloud read. |
| `read_times` | How the gateway answered in the last hour, for full and power-only reads: `count`, `median_s`, `slowest_s`, `failed`, `timeouts` and the connection `paths` used; `loop_delay_ms` (how late Home Assistant ran a task: high values mean Home Assistant was busy, not the gateway slow); and `dispatch_level_age_s` (how old the battery level was at battery dispatch renewals). Not recorded. |

*Needs attention* about the cloud only appears when **no** backup can change settings; a single failing backup gets its own repair instead.
