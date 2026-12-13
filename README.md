# Tesla Powerwall TEDAPI for Home Assistant

[![hacs](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz)
[![Validate](https://github.com/gouldjames/ha-powerwall-tedapi-fork/actions/workflows/validate.yml/badge.svg)](https://github.com/gouldjames/ha-powerwall-tedapi-fork/actions/workflows/validate.yml)
[![Tests](https://github.com/gouldjames/ha-powerwall-tedapi-fork/actions/workflows/tests.yml/badge.svg)](https://github.com/gouldjames/ha-powerwall-tedapi-fork/actions/workflows/tests.yml)

> **This is a fork of [cnapagoda/ha-powerwall-tedapi](https://github.com/cnapagoda/ha-powerwall-tedapi)** with safety and security fixes: battery floors that fail closed, safer off-grid runs, signed MQTT commands, a gateway address followed only with its certificate, and tariff checks that compare times too. See the [changelog](CHANGELOG.md) for 2.10.1, including what changes when you upgrade. Report problems with this version [here](https://github.com/gouldjames/ha-powerwall-tedapi-fork/issues), not upstream.

Local monitoring and control of a Tesla Powerwall from Home Assistant, through the gateway's own interface (TEDAPI). Built on [aiopytedapi](https://pypi.org/project/aiopytedapi/). Works with the **Powerwall 3**, and with Powerwall 2 / Powerwall+ where the firmware supports it.

<img src="https://raw.githubusercontent.com/gouldjames/ha-powerwall-tedapi-fork/main/docs/images/setup-10-device.png" alt="Device page with controls and sensors" width="640">

## What you get

- **Live readings every 30 seconds, without the cloud:** solar, battery, grid and home power, battery level, lifetime and daily energy for the Energy dashboard, battery health per pack, temperatures, fans, grid voltage and frequency, per-input solar on a Powerwall 3. Optional fast polling reads power as often as every 5 seconds.
- **Where your energy goes:** solar, battery and grid flows in kWh, what the Powerwall uses itself, battery round-trip efficiency and a long-term capacity trend.
- **Phase and meter detail:** voltage per phase and the gateway's meter readings, where the gateway reports them.
- **Several Powerwalls:** optionally one device per Powerwall and Expansion Pack, linked to the gateway. A follower Powerwall that can't be read is still listed.
- **Control from your local network:** operation mode, backup reserve, grid charging and grid export.
- **Battery dispatch:** charge or discharge at a set power, to a target level, or one way only, for price-based automations. Use the actions [`tesla_tedapi.dispatch_battery_power`, `freeze_battery`, `charge_to` and `discharge_to`](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/actions.md#battery-dispatch-start-here).
- **Backup tools:** start a max backup, follow Storm Watch, test your backup by going off-grid with an automatic reconnect.
- **Dashboard buttons:** stop a battery dispatch, hold the battery, start or cancel a max backup, postpone a calibration or reconnect to the grid with one press.
- **Knows when something is wrong:** Tesla's alert codes in plain language, a **Problem** sensor, repairs, grid outage history and firmware update notices.
- **Gateway network and site limits:** network connection and signal, site import and export limits (to read and to set), registered keys, and battery calibration delays.
- **Keeps working when it can't reach the gateway:** an optional Tesla cloud backup (your Tesla account, Tesla Fleet or Teslemetry) keeps the settings usable, and can also show power, battery level, energy remaining and the grid status. Or none at all: with **Local only**, nothing the integration does reaches Tesla's servers.
- **Cloud only, when there's no way to the gateway:** readings and settings through a Tesla sign-in alone, and a local connection can be added later without losing entities.
- **More from the cloud backup:** Wall Connector power and state, and Tesla's tariff as buy and sell price sensors and calendars.
- **Optional MQTT:** readings, settings, status and events on your MQTT broker, and optional commands, for tools outside Home Assistant ([topics](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/mqtt.md)).
- **A setup wizard:** it finds the Powerwall on your network and registers the access key for you. No command line. It also handles a gateway that refuses its customer login.
- **Works with energy planners:** [Predbat](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/predbat.md), [EMHASS](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/emhass.md), [HAEO](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/haeo.md) and [evcc](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/evcc.md) can control the battery locally.
- **Ready-made blueprints** for cheap charging, price spikes, negative feed-in, time-of-use, reserve schedules, storms, outages, surplus solar and alerts.

> ⚠️ **Not affiliated with Tesla.** It talks to the gateway through its local interface (TEDAPI), which Tesla can change at any time. Battery dispatch overrides your export setting (not the site limits your installer set) and may affect your warranty; going off-grid disconnects your house from the grid. Read [Safety](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/safety.md) before you use them.

**Disclaimer.** This integration is provided "as is", without warranty of any kind, under the MIT license. It controls electrical equipment through interfaces Tesla doesn't document, and nobody knows every way that could go wrong. You are responsible for how you use it: for staying within what your installation can safely carry, your network operator's rules (including export limits) and your Powerwall warranty. The author is not liable for any damage, loss, cost or penalty that results.

## Quick start

1. **Install** through HACS: Add it to HACS as a custom repository first: **HACS → ⋮ → Custom repositories**, `https://github.com/gouldjames/ha-powerwall-tedapi-fork`, type **Integration** (the button below does this). If you installed the upstream version from the HACS default store, remove it in HACS first; its setup stays in Home Assistant. Then search for **Tesla Powerwall TEDAPI**, download it, and restart Home Assistant.

   [![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=gouldjames&repository=ha-powerwall-tedapi-fork&category=integration)

2. **Find the gateway password.** It's on the QR sticker inside the Powerwall's cover (Powerwall 3: behind the front glass, lower left).
3. **Add the integration:** **Settings → Devices & services → Add integration → Tesla Powerwall TEDAPI** (or **Add** under *Discovered*).

   [![Add integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=tesla_tedapi)

4. **Choose *Register a new key*,** sign in to Tesla once, then switch the Powerwall's **On/Off switch off for about 15 seconds and back on** within 10 minutes. The wizard notices the confirmation by itself.
5. **Add the energy sensors to the Energy dashboard** ([how](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/energy-dashboard.md)).

The full walkthrough, with screenshots and the other ways to connect, is in **[Quick start](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/quick-start.md)** and **[Setup](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/setup.md)**.

## Requirements

| | |
|---|---|
| Home Assistant | 2026.1 or newer (2026.3 or newer shows the integration's icon). Only Home Assistant releases from the last 12 months are supported. |
| Powerwall | Powerwall 3 is tested. Powerwall 2 / Powerwall+ work for signed access if the firmware supports it, and over Wi-Fi with the gateway password. See [Compatibility](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/compatibility.md). |
| Network | Signed connection (recommended): the gateway on your home network. Wi-Fi password connection: Home Assistant joined to the Powerwall's own Wi-Fi `192.168.91.1`. Cloud only: no path to the Powerwall needed. See [Which connection?](#which-connection) |
| Tesla sign-in | Signed connection: one sign-in, needed once to register the key: your **Tesla account**, **Teslemetry** or **Tesla Fleet**. Optional afterwards: keep it as the cloud backup, or remove it (local only). Wi-Fi password connection: none. Cloud only: one sign-in, which is kept. |
| Languages | English, German, French, Dutch, Spanish, Italian, Polish, Brazilian Portuguese. |

## Documentation

| Getting started | Using it | Reference | Help |
|---|---|---|---|
| [Quick start](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/quick-start.md) | [Energy dashboard](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/energy-dashboard.md) | [Entities](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/entities.md) | [Troubleshooting](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/troubleshooting.md) |
| [Setup in detail](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/setup.md) | [Dashboards](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/dashboards.md) | [Actions](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/actions.md) | [FAQ](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/faq.md) |
| [Configuration](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/configuration.md) | [Automations & blueprints](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/automations.md) | [Events](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/events.md) | [Compatibility](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/compatibility.md) |
| [Migrating from another integration](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/migration.md) | [Alerts](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/alerts.md) | [Cloud backup](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/cloud-backup.md) | [Safety](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/safety.md) |
| | [Tesla tariff](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/tesla-tariff.md) | [Dropped settings](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/dropped-settings.md) | [How it works & limitations](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/how-it-works.md) |
| | Energy planners: [Predbat](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/predbat.md), [EMHASS](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/emhass.md), [HAEO](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/haeo.md), [evcc](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/evcc.md) | [MQTT](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/mqtt.md) | |

## Which connection?

The signed and Wi-Fi password connections use the gateway's local interface (TEDAPI). The signed one (*v1r*) adds a key that your Powerwall trusts, which unlocks local control. Cloud only is for a Powerwall that Home Assistant can't reach on the network.

| | Signed (v1r), recommended | Wi-Fi password | Cloud only |
|---|---|---|---|
| Readings | ✅ local | ✅ local | ☁️ power, battery level and grid status, every 1 to 5 minutes |
| Change mode, reserve, grid charging, export | ✅ local (cloud backup if set up) | ☁️ only through a cloud backup | ☁️ |
| Battery dispatch, max backup, go off-grid | ✅ | ❌ | ❌ |
| Energy counters, alerts, battery packs | ✅ | ✅ | ❌ |
| Reaches the Powerwall at | Its home-network address, or its Wi-Fi | Its Wi-Fi only (Home Assistant must join `TeslaPW_…`) | Tesla's cloud |
| Needs | The gateway password, and a key the wizard registers once with **one** Tesla sign-in: your Tesla account, Teslemetry or Tesla Fleet | The gateway password. No Tesla sign-in | A Tesla sign-in, which is kept |

A gateway that refuses its customer login can still use the signed connection, on the key alone and without the gateway's energy counters: see [Which password?](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/setup.md#which-password)

Which sign-in to use: see [Setup](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/setup.md#which-connection-and-which-sign-in).

## Getting help

- Check [Troubleshooting](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/troubleshooting.md) and the [FAQ](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/faq.md).
- Open an [issue](https://github.com/gouldjames/ha-powerwall-tedapi-fork/issues/new/choose) with the integration's diagnostics attached (**Settings → Devices & services → Tesla Powerwall TEDAPI → ⋮ → Download diagnostics**).
- Running it on a Powerwall 2, Powerwall+ or several Powerwalls? A [hardware report](https://github.com/gouldjames/ha-powerwall-tedapi-fork/issues/new?template=hardware_report.yml) helps everyone.
- Security issues: report them privately, see [SECURITY.md](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/SECURITY.md).

## Credits

- [pypowerwall](https://github.com/jasonacox/pypowerwall) by Jason Cox and contributors: the TEDAPI, v1r signing, dispatch and Tesla login work this integration was built on until 2.10.0, and that aiopytedapi is ported from.
- [aiopytedapi](https://github.com/cnapagoda/aiopytedapi): the async TEDAPI and Tesla Owner API client this integration uses.
- [Tesla-API](https://github.com/Matthew1471/Tesla-API) research by Matthew1471 into the gateway's battery dispatch fields.
- [BJReplay](https://github.com/BJReplay) for testing on a Powerwall 2 with a Backup Gateway 1: setup, readings, settings, battery dispatch, max backup and going off-grid over the signed connection, and for the calibration alert blueprint idea.

## Contributing

See [CONTRIBUTING.md](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/CONTRIBUTING.md) and the [Code of Conduct](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/CODE_OF_CONDUCT.md). What changed in each version is in the [CHANGELOG](https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/CHANGELOG.md).

## License

MIT

