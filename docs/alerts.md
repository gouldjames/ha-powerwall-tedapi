# Alerts

The gateway reports status and fault codes such as `SystemConnectedToGrid`, `BackfeedLimited` or `BatteryFault`. Tesla doesn't document them, so the integration has a built-in list that gives each known code a plain-language description (in Home Assistant's language) and a severity. A code it doesn't know is shown by its raw name as a `notice`.

Alerts come from the gateway itself, so a [cloud-only](setup.md#d-cloud-only-no-local-connection) entry has none of the alert entities.

## Severities

| Severity | Meaning | Do I need to act? |
|---|---|---|
| `status` | Normal operation: connected to the grid, battery full, export limited. | No. |
| `notice` | Unusual but harmless, or a code not in the list yet. | No. If it's an unknown code, please [report it](#help-improve-the-list). |
| `warning` | Expected for a few minutes while the Powerwall restarts or its On/Off switch is used. | Only if it lasts: then **Problem** turns on. |
| `fault` | The Powerwall reports a fault. | If it lasts, check the Tesla app and contact your installer or Tesla. |

## Where alerts appear

| Where | What it shows |
|---|---|
| **Problem** (binary sensor) | On when a warning or fault has lasted the **Problem delay** (10 minutes by default; at least 30 minutes for *Backup check failed*, which is often brief). Its `problems` attribute lists them. **This is the one to notify on.** |
| **Settings → Repairs** | One entry per lasting warning or fault, with an explanation. It disappears when the alert clears. |
| **Alert level** (sensor) | The most serious active alert: *OK* (only status alerts), *Notice*, *Warning* or *Fault*. |
| **Active alerts** (sensor) | A short readable list, most serious first, for example "Built-in solar inputs off · Connected to the grid · Firmware update succeeded". |
| **Alerts** (sensor) | The number of alerts. Attribute `details`: each alert's severity, description, start time and source (gateway or battery pack). A reading that came without alert data (for example while the gateway times out) keeps the last list. |
| **Alert** (event entity) | Every notice, warning or fault raised or cleared. Shown in the device's activity and the logbook; automations can trigger on it. Status alerts are left out unless you turn on **Alert events for status alerts too**: some (such as *Export limited*) come and go every few minutes. |

The gateway doesn't say when an alert started, so the start time is when Home Assistant first saw it. It's kept across restarts.

## Notify on a lasting problem

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.powerwall_tedapi_problem
    to: "on"
actions:
  - action: notify.notify
    data:
      title: Powerwall problem
      message: >-
        {{ state_attr('binary_sensor.powerwall_tedapi_problem', 'problems')
           | map(attribute='description') | join(', ') }}
```

The **[Problem alert](automations.md#blueprints)** blueprint does this for you.

## Dashboard card

```yaml
type: markdown
title: Powerwall alerts
content: >-
  {% set icon = {'fault': '🔴', 'warning': '🟠', 'notice': '🔵', 'status': '⚪'} %}
  {% for a in state_attr('sensor.powerwall_tedapi_alerts', 'details') or [] %}
  {{ icon[a.severity] }} **{{ a.description }}** · `{{ a.alert }}` · since {{ as_timestamp(a.since) | timestamp_custom('%d %b %H:%M') }}
  {% else %}
  No alerts.
  {% endfor %}
```

More cards in [Dashboards](dashboards.md).

## Battery calibration

Now and then the Powerwall calibrates its battery's charge level. It runs the battery almost empty, **at full power and exporting whatever the operation mode and export setting**, then charges it to full. With a feed-in price below zero that can cost money.

- **Battery calibrating** (binary sensor) is on while a calibration runs, and while one postponed in the Tesla app waits. Its attributes say when it started, and when and how the last one ended.
- The alert is `CalibrationRequested`, a status alert. On a Powerwall 3 it appears as the calibration starts, not ahead of it; some firmware also reports `BatteryCalibration`.
- The **[Calibration alert](automations.md#blueprints)** blueprint sends a notification with a button to postpone it. The Tesla app can postpone it too.
- The **Delay battery calibration** button postpones it by 24 hours. It's available while **Battery calibrating** is on and a delay is left.
- Postponing can't be undone, and only a limited number of postponements is allowed: see [`delay_battery_calibration`](actions.md#tesla_tedapidelay_battery_calibration).

## Known codes

| Code | Severity | Short label | Description |
|---|---|---|---|
| `SystemConnectedToGrid` | status | Connected to the grid | Connected to the grid |
| `FWUpdateSucceeded` | status | Firmware update succeeded | The last firmware update installed successfully |
| `BAGGR_a007_EndOfCharge` | status | Battery is full | Battery is full |
| `BackfeedLimited` | status | Export limited | Export to the grid is being limited (export setting or export limit) |
| `ChargeOnlyFromSolarOverride` | status | Grid charging allowed | Charging from the grid is allowed; the solar-only charging rule is overridden |
| `SolarChargeOnlyLimited` | status | Charge limited to solar | A charge was asked for, but only solar may charge the battery right now |
| `SelfConsumptionReservedLimit` | status | At backup reserve | Battery is at the backup reserve |
| `RampRateLimited` | status | Power ramp limited | How fast the power may change is being limited (seen often while charging) |
| `PCH_a054_pwsDisabledMpptEnableLine` | status | Built-in solar inputs off | The Powerwall's built-in solar inputs (MPPT) are off, normal when solar uses a separate inverter |
| `BMS_a045_SW_SOC_Change` | status | Charge level recalibrated | Battery recalibrated its state of charge (seen on a Powerwall 3 as a calibration ended; turns **Battery calibrating** off) |
| `BatteryCalibration` | status | Battery calibrating | Battery is calibrating its charge level (also **Battery calibrating**) |
| `CalibrationRequested` | status | Calibration requested | A battery calibration has started, or one postponed in the Tesla app is waiting: it may run the battery almost empty, exporting whatever the settings, then charge it to full (also **Battery calibrating**) |
| `RealPowerConfigLimited` | status | Power limited by settings | Power is held below a configured limit |
| `GridCodesWrite` | status | Writing grid settings | The gateway is writing its grid-code settings |
| `PodCommissionTime` | status | Battery commissioning | A battery is recording its commissioning time |
| `BMS_a089_LifeModel_StoDcrGrowth_Change` | status | Ageing estimate updated | Battery updated its ageing estimate |
| `EnergyAccumulatorIrrational` | notice | Energy counter jump | An energy counter jumped implausibly |
| `OpticasterRetry` | notice | Optimiser retrying | The gateway's energy optimiser is retrying |
| `EVSEMIA` | notice | EV charger not responding | The gateway can't reach an EV charger (Wall Connector) |
| `UserEVSEMIA` | notice | EV charger not responding (user alert) | The gateway can't reach an EV charger (Wall Connector), user-facing alert |
| `EVSENotChargingWhenAllowed` | notice | EV charger not charging | An EV charger (Wall Connector) is not charging although it is allowed to |
| `BMS_a023_SW_Assertion` | notice | Battery software error | Battery management software reported an internal error (seen on a Powerwall 3 as a calibration ended; turns **Battery calibrating** off) |
| `PWS_a082_PowerLimits` | notice | Power held at a limit | The Powerwall held its power at a limit for a moment (seen while exporting at the site's export limit) |
| `HighControlLoopJitter` | notice | Control timing irregular | The gateway's control timing was briefly irregular (seen during full-power export) |
| `BMS_a083_Nvram_Filecache` | notice | Battery data cache problem | Battery management reported a problem with its stored-data cache (seen after a firmware update) |
| `PWS_a091_NvmmMigrateStuck` | notice | Memory migration unfinished | A memory migration in the Powerwall hasn't finished (seen after a firmware update) |
| `PWS_a007_MciPvIrrationalABC` | notice | Solar readings implausible | The Powerwall found its solar input readings (A–C) implausible (seen around sunrise) |
| `PWS_a008_MciPvIrrationalDEF` | notice | Solar readings implausible (D–F) | The Powerwall found its solar input readings (D–F) implausible |
| `PWS_a039_PvUnavailable` | notice | Solar inputs unavailable | The Powerwall reported its solar inputs as unavailable (seen for a few seconds) |
| `PCH_a032_invLostCurrentControl` | notice | Inverter lost current control | The Powerwall's inverter reported that it lost control of its current |
| `PWS_a088_AfciSvmBaselineArc` | notice | Arc-fault baseline arc | The Powerwall's arc-fault detector reported an arc in its baseline measurement |
| `PWS_a083_AfciSvmTriggered` | notice | Arc-fault detector triggered | The Powerwall's arc-fault detector was triggered |
| `PWS_a067_AfciEarlyWarning` | notice | Arc-fault early warning | The Powerwall's arc-fault detector raised an early warning |
| `PWS_a068_AfciLateWarning` | notice | Arc-fault late warning | The Powerwall's arc-fault detector raised a late warning |
| `PWS_a011_AfciFaultData1` | notice | Arc-fault data 1 | Detail data from the Powerwall's arc-fault detector (seen together with other arc-fault alerts) |
| `PWS_a022_AfciFaultData2` | notice | Arc-fault data 2 | Detail data from the Powerwall's arc-fault detector (seen together with other arc-fault alerts) |
| `PWS_a023_AfciFaultData3` | notice | Arc-fault data 3 | Detail data from the Powerwall's arc-fault detector (seen together with other arc-fault alerts) |
| `PWS_a026_AfciFaultData6` | notice | Arc-fault data 6 | Detail data from the Powerwall's arc-fault detector (seen together with other arc-fault alerts) |
| `IslandChecksFailed` | warning | Backup check failed | Backup readiness check failed (normal for a few minutes when the battery fills or after a restart) |
| `BatteryComms` | warning | Battery comms lost | The gateway can't communicate with a battery |
| `PVInverterComms` | warning | Solar inverter comms lost | Lost communication with the solar inverter |
| `SolarMeterComms` | warning | Solar meter comms lost | Lost communication with the solar meter (brief dropouts are common) |
| `IEEE1547Trip` | warning | Grid protection trip | Grid-connection protection tripped (grid voltage or frequency out of range) |
| `DisallowService` | warning | Gateway not ready | Gateway is not ready for service |
| `PCH_a053_pwsDisabledInvEnableLine` | warning | Inverter disabled | Inverter is disabled |
| `PCH_a055_pwsDisabledDcdcEnableLine` | warning | DC-DC converter disabled | Battery DC-DC converter is disabled |
| `PWS_a014_HvpNotActive` | warning | Battery controller inactive | Battery high-voltage controller is not active |
| `PWS_a021_HvpMia` | warning | Battery controller not responding | Battery high-voltage controller is not responding |
| `PWS_a010_AfciFault` | warning | Arc-fault detector fault | The Powerwall's arc-fault detector reported a fault |
| `BAGGR_a005_NumBatteriesExpectedMismatch` | warning | Battery packs missing | Fewer battery packs found than expected |
| `BMS_a037_SW_NVRAM_Config_Error` | warning | Battery settings error | Battery management settings could not be read |
| `BatteryFault` | fault | Battery fault | Battery fault |
| `SystemShutdown` | fault | System shut down | System shut down |
| `PWS_a009_Rsd` | fault | Rapid shutdown active | Rapid shutdown is active (On/Off switch or rapid-shutdown button) |
| `PWS_a014_HvpFault` | fault | Battery controller fault | Battery high-voltage controller fault |
| `PWS_a044_HvpRsdFault` | fault | Rapid-shutdown fault | Battery rapid-shutdown fault |
| `PWS_a045_BattVRationality` | fault | Battery voltage implausible | Battery voltage reading is implausible |

Descriptions come from the code names and from how the alerts behave on real systems (pypowerwall and community reports). They are a best effort, not Tesla's definitions.

## Help improve the list

If you see a code that the integration describes wrongly or doesn't know, please [open an issue](https://github.com/gouldjames/ha-powerwall-tedapi-fork/issues/new/choose) with:

- the code (from the **Alerts** sensor's `alerts` attribute),
- what the Powerwall was doing at the time (charging, a restart, an outage, a firmware update), and
- how long it lasted.
