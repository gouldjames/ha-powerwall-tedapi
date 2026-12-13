# Dashboards

Ready-to-paste cards. Add a card, choose **Manual** (or **Show code editor**), and paste. Replace the entity IDs if yours differ ([how to find them](README.md#conventions-in-these-pages)).

A complete dashboard with most of these is in [`examples/dashboard.yaml`](../examples/dashboard.yaml).

The cards assume a local connection with the gateway's energy counters. A [cloud-only](setup.md#d-cloud-only-no-local-connection) entry has the power, battery level, grid status and settings entities only; on a [signed connection without the customer login](setup.md#which-password) the cards under [Today's energy](#todays-energy), **Battery round-trip efficiency** and [What the Powerwall uses itself](#what-the-powerwall-uses-itself) have nothing to show.

- [Battery at a glance](#battery-at-a-glance)
- [Settings](#settings)
- [Action buttons](#action-buttons)
- [Charge and export buttons](#charge-and-export-buttons)
- [Power flow](#power-flow)
- [Today's energy](#todays-energy)
- [Alerts](#alerts)
- [Grid outages](#grid-outages)
- [Battery health](#battery-health)
- [Energy flows](#energy-flows)

## Battery at a glance

```yaml
type: gauge
entity: sensor.powerwall_tedapi_battery_level
name: Powerwall
min: 0
max: 100
needle: true
severity:
  red: 0
  yellow: 20
  green: 40
```

```yaml
type: glance
columns: 4
entities:
  - entity: sensor.powerwall_tedapi_solar_power
    name: Solar
  - entity: sensor.powerwall_tedapi_battery_power
    name: Battery
  - entity: sensor.powerwall_tedapi_grid_power
    name: Grid
  - entity: sensor.powerwall_tedapi_home_power
    name: Home
```

## Settings

Tile cards with controls. The select options show the Tesla app's names (*Self-Powered*, *Time-Based Control*, …).

```yaml
type: grid
columns: 2
square: false
cards:
  - type: tile
    entity: select.powerwall_tedapi_operation_mode
    features:
      - type: select-options
  - type: tile
    entity: select.powerwall_tedapi_grid_export_mode
    features:
      - type: select-options
  - type: tile
    entity: number.powerwall_tedapi_backup_reserve
    features:
      - type: numeric-input
        style: slider
  - type: tile
    entity: switch.powerwall_tedapi_grid_charging
```

If your Home Assistant version doesn't know a tile feature, use an entities card instead:

```yaml
type: entities
title: Powerwall settings
entities:
  - select.powerwall_tedapi_operation_mode
  - number.powerwall_tedapi_backup_reserve
  - switch.powerwall_tedapi_grid_charging
  - select.powerwall_tedapi_grid_export_mode
```

## Action buttons

With a signed connection the integration has [buttons](entities.md#buttons) for its commands. Three of them end something: **Stop battery dispatch**, **Cancel max backup** and **Reconnect to the grid**. The simplest card lists them, each with a *Press* button:

```yaml
type: entities
title: Powerwall commands
entities:
  - button.powerwall_tedapi_stop_battery_dispatch
  - button.powerwall_tedapi_cancel_max_backup
  - button.powerwall_tedapi_reconnect_to_the_grid
```

The buttons that start something go in the same way: **Start max backup** (24 hours), **Freeze battery (charge only)** and **(discharge only)**, and **Delay battery calibration**. **Go off-grid** is disabled by default, because one press disconnects the house.

Or as large buttons, each asking for confirmation first. *Max backup 6 h* calls the [action](actions.md#tesla_tedapistart_max_backup), because the **Start max backup** button always runs 24 hours. *Go off-grid* is left out on purpose: enable its button knowingly, or run the action from an automation with your own duration and battery floor (see [Safety](safety.md#going-off-grid)).

```yaml
type: grid
columns: 3
square: false
cards:
  - type: button
    entity: button.powerwall_tedapi_stop_battery_dispatch
    name: Stop dispatch
    tap_action:
      action: perform-action
      perform_action: button.press
      target:
        entity_id: button.powerwall_tedapi_stop_battery_dispatch
      confirmation:
        text: Hand the battery back to the Powerwall?
  - type: button
    name: Max backup 6 h
    icon: mdi:shield-home
    tap_action:
      action: perform-action
      perform_action: tesla_tedapi.start_max_backup
      data:
        duration_minutes: 360
      confirmation:
        text: Charge to full and hold it for 6 hours?
  - type: button
    entity: button.powerwall_tedapi_cancel_max_backup
    name: Cancel max backup
    tap_action:
      action: perform-action
      perform_action: button.press
      target:
        entity_id: button.powerwall_tedapi_cancel_max_backup
      confirmation:
        text: End the max backup?
```

Show the running dispatch next to them:

```yaml
type: conditional
conditions:
  - condition: state
    entity: binary_sensor.powerwall_tedapi_dispatch_active
    state: "on"
card:
  type: markdown
  content: >-
    {% set e = 'binary_sensor.powerwall_tedapi_dispatch_active' %}
    **Dispatch running:** {{ state_attr(e, 'power_watts') | int }} W
    {%- if state_attr(e, 'freeze') %} ({{ state_attr(e, 'freeze') | replace('_', ' ') }}){% endif %}
    until {{ as_timestamp(state_attr(e, 'ends')) | timestamp_custom('%H:%M') }}
    {%- if state_attr(e, 'target_soc') %}, target {{ state_attr(e, 'target_soc') }} %{% endif %}.
```

## Charge and export buttons

One tap starts a [battery dispatch](actions.md#battery-dispatch-start-here): charge to a level, export down to a level, or keep the battery from discharging. Each one stops by itself at the level or the time limit, and **Stop dispatch** (above) ends it early. Change the numbers to suit.

```yaml
type: grid
columns: 3
square: false
cards:
  - type: button
    name: Charge to 80 %
    icon: mdi:battery-charging-80
    tap_action:
      action: perform-action
      perform_action: tesla_tedapi.charge_to
      data:
        target_soc: 80
        power_watts: 5000
        max_minutes: 180
      confirmation:
        text: Charge at 5 kW until the battery is at 80 %?
  - type: button
    name: Export to 40 %
    icon: mdi:transmission-tower-export
    tap_action:
      action: perform-action
      perform_action: tesla_tedapi.discharge_to
      data:
        target_soc: 40
        power_watts: 5000
        max_minutes: 60
      confirmation:
        text: Export at 5 kW until the battery is down to 40 %?
  - type: button
    name: Don't discharge 1 h
    icon: mdi:battery-lock
    tap_action:
      action: perform-action
      perform_action: tesla_tedapi.freeze_battery
      data:
        direction: charge_only
        duration_seconds: 3600
      confirmation:
        text: Keep the battery from discharging for 1 hour? The home runs from the grid when solar isn't enough.
```

*Charge* takes grid power only while **Grid charging** is on, and *Export* exports whatever the export setting says: see [`charge_to` / `discharge_to`](actions.md#tesla_tedapicharge_to--tesla_tedapidischarge_to) and [`freeze_battery`](actions.md#tesla_tedapifreeze_battery).

### With sliders

To choose the level and the power on the dashboard, add two **Number** helpers (**Settings → Devices & services → Helpers**): *Powerwall button level* (1 to 100 %) and *Powerwall button power* (100 W up to your **Largest dispatch power**). A button can't read a helper by itself, so two scripts pass the values on:

```yaml
# scripts.yaml
powerwall_charge_to_level:
  alias: Powerwall charge to level
  sequence:
    - action: tesla_tedapi.charge_to
      data:
        target_soc: "{{ states('input_number.powerwall_button_level') | int }}"
        power_watts: "{{ states('input_number.powerwall_button_power') | int }}"
        max_minutes: 180
powerwall_export_to_level:
  alias: Powerwall export to level
  sequence:
    - action: tesla_tedapi.discharge_to
      data:
        target_soc: "{{ states('input_number.powerwall_button_level') | int }}"
        power_watts: "{{ states('input_number.powerwall_button_power') | int }}"
        max_minutes: 120
```

```yaml
type: entities
title: Charge or export to a level
entities:
  - input_number.powerwall_button_level
  - input_number.powerwall_button_power
  - type: button
    name: Charge to this level
    icon: mdi:battery-charging
    action_name: Start
    tap_action:
      action: perform-action
      perform_action: script.powerwall_charge_to_level
      confirmation:
        text: Charge the battery to the level shown?
  - type: button
    name: Export to this level
    icon: mdi:transmission-tower-export
    action_name: Start
    tap_action:
      action: perform-action
      perform_action: script.powerwall_export_to_level
      confirmation:
        text: Export until the battery is down to the level shown?
```

### Postpone a calibration

This button shows only while **Battery calibrating** is on, because a [delay](actions.md#tesla_tedapidelay_battery_calibration) can't be undone and the gateway allows only a few. The [Calibration alert](automations.md) blueprint offers the same from a notification. The **Delay battery calibration** button is the simpler choice: it postpones by 24 hours and is itself only available while a calibration runs and a delay is left.

```yaml
type: conditional
conditions:
  - condition: state
    entity: binary_sensor.powerwall_tedapi_battery_calibrating
    state: "on"
card:
  type: button
  name: Postpone calibration 24 h
  icon: mdi:calendar-clock
  tap_action:
    action: perform-action
    perform_action: tesla_tedapi.delay_battery_calibration
    data:
      delay_hours: 24
    confirmation:
      text: Postpone the battery calibration by 24 hours? This can't be undone, and the number of delays is limited.
```

## Power flow

### Home Assistant's own energy cards

Once the [Energy dashboard](energy-dashboard.md) is set up, its cards work on any dashboard:

```yaml
type: energy-distribution
link_dashboard: true
```

### Power Flow Card Plus (HACS)

[Power Flow Card Plus](https://github.com/flixlix/power-flow-card-plus) shows live power. Install it from HACS (**Frontend**), then:

```yaml
type: custom:power-flow-card-plus
entities:
  grid:
    entity: sensor.powerwall_tedapi_grid_power
  solar:
    entity: sensor.powerwall_tedapi_solar_power
  battery:
    entity: sensor.powerwall_tedapi_battery_power
    state_of_charge: sensor.powerwall_tedapi_battery_level
  home:
    entity: sensor.powerwall_tedapi_home_power
watt_threshold: 1000
```

The combined sensors use Home Assistant's convention (battery + discharging, grid + importing). If an arrow points the wrong way, add `invert_state: true` under that entity, or give the card the split sensors (**Battery charge power** / **Battery discharge power**, **Grid import power** / **Grid export power**) as described in its documentation.

## Today's energy

The *today* sensors are disabled by default: enable them on the device page first (they're listed under *entities not shown*).

```yaml
type: entities
title: Today
entities:
  - entity: sensor.powerwall_tedapi_solar_energy_produced_today
    name: Solar
  - entity: sensor.powerwall_tedapi_home_energy_consumed_today
    name: Home
  - entity: sensor.powerwall_tedapi_grid_energy_imported_today
    name: Imported
  - entity: sensor.powerwall_tedapi_grid_energy_exported_today
    name: Exported
  - entity: sensor.powerwall_tedapi_battery_energy_charged_today
    name: Battery in
  - entity: sensor.powerwall_tedapi_battery_energy_discharged_today
    name: Battery out
```

```yaml
type: history-graph
title: Last 24 hours
hours_to_show: 24
entities:
  - entity: sensor.powerwall_tedapi_solar_power
    name: Solar
  - entity: sensor.powerwall_tedapi_home_power
    name: Home
  - entity: sensor.powerwall_tedapi_grid_power
    name: Grid
  - entity: sensor.powerwall_tedapi_battery_power
    name: Battery
```

## Alerts

Shows nothing while all is well:

```yaml
type: conditional
conditions:
  - condition: state
    entity: sensor.powerwall_tedapi_alert_level
    state_not: ok
card:
  type: markdown
  title: Powerwall alerts
  content: >-
    {% set icon = {'fault': '🔴', 'warning': '🟠', 'notice': '🔵', 'status': '⚪'} %}
    {% for a in state_attr('sensor.powerwall_tedapi_alerts', 'details') or []
       if a.severity != 'status' %}
    {{ icon[a.severity] }} **{{ a.description }}** · since {{ as_timestamp(a.since) | timestamp_custom('%d %b %H:%M') }}
    {% endfor %}
```

The full list, status alerts included, is in [Alerts](alerts.md#dashboard-card).

## Grid outages

```yaml
type: entities
title: Grid
entities:
  - binary_sensor.powerwall_tedapi_grid_connected
  - sensor.powerwall_tedapi_backup_time_remaining
  - sensor.powerwall_tedapi_last_grid_outage
  - sensor.powerwall_tedapi_last_grid_outage_duration
  - sensor.powerwall_tedapi_grid_outages_this_month
  - sensor.powerwall_tedapi_grid_outage_time_this_month
```

## Battery health

```yaml
type: entities
title: Battery health
entities:
  - sensor.powerwall_tedapi_battery_health
  - sensor.powerwall_tedapi_battery_full_capacity
  - sensor.powerwall_tedapi_battery_round_trip_efficiency
  - sensor.powerwall_tedapi_battery_capacity_trend
  - sensor.powerwall_tedapi_powerwall_3_cycles
  - sensor.powerwall_tedapi_powerwall_3_temperature
  - sensor.powerwall_tedapi_setup_health
```

Per-pack entity IDs follow the pack's name (*Powerwall 3*, *Expansion Pack*, …); check yours on the device page.

## Energy flows

Where the energy went, as a bar per flow. Change `period` to `week` or `month` for longer views.

```yaml
type: statistics-graph
title: Energy flows today
chart_type: bar
period: hour
days_to_show: 1
stat_types:
  - change
entities:
  - sensor.powerwall_tedapi_solar_to_home_energy
  - sensor.powerwall_tedapi_solar_to_battery_energy
  - sensor.powerwall_tedapi_solar_to_grid_energy
  - sensor.powerwall_tedapi_battery_to_home_energy
  - sensor.powerwall_tedapi_battery_to_grid_energy
  - sensor.powerwall_tedapi_grid_to_home_energy
  - sensor.powerwall_tedapi_grid_to_battery_energy
```

### What the Powerwall uses itself

**Own use energy** counts what the Powerwall uses itself for conversion and standby: the gateway counts that as home consumption, and the three **… to home energy** flows don't have it. Chart how much it rises:

```yaml
type: statistics-graph
title: Powerwall own use
chart_type: bar
period: day
days_to_show: 14
stat_types:
  - change
entities:
  - sensor.powerwall_tedapi_own_use_energy
```

- 1 kWh in a day is about 42 W on average. Expect more on days when the battery charges or discharges hard.
- For a daily kWh sensor, add a **Utility Meter** helper on it.
- It's derived, not measured, and nothing is counted for time the gateway couldn't be read.
