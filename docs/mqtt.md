# MQTT

The integration can publish the Powerwall's readings, settings, status and events to MQTT, for tools outside Home Assistant (Node-RED, Grafana or Telegraf, evcc, your own scripts). It's **off by default** and optional: nothing changes unless you turn it on.

- [Turning it on](#turning-it-on)
- [Topics](#topics)
- [Payloads](#payloads)
- [Commands](#commands)
- [Examples](#examples)
- [Notes](#notes)

## Turning it on

1. Set up Home Assistant's [MQTT integration](https://www.home-assistant.io/integrations/mqtt/) with your broker (for example the Mosquitto broker app). This integration publishes through it: there are no broker settings of its own.
2. **Settings → Devices & services → Tesla Powerwall TEDAPI → Configure → MQTT.** Turn on **Publish to MQTT** and choose a **Base topic** (default `tesla_tedapi/powerwall`; a second Powerwall gets `tesla_tedapi/powerwall_2`).

Turning it off, or changing the base topic, removes the retained messages under the old base topic. So does removing the integration. If the MQTT integration isn't set up, a repair says so and everything else keeps working; publishing starts by itself within 5 minutes once it is.

## Topics

| Topic | Retained | Sent |
|---|---|---|
| `<base>/availability` | yes | `online` while the gateway answers, `offline` otherwise and when the integration stops (plain text) |
| `<base>/power` | yes | every reading (with fast polling, every fast poll) |
| `<base>/battery` | yes | every full reading |
| `<base>/energy` | yes | every full reading |
| `<base>/settings` | yes | every reading that has them, also after a change |
| `<base>/status` | yes | every reading |
| `<base>/event/<name>` | no | when it happens: `alert`, `dispatch_ended`, `off_grid_ended`, `grid_outage`, `firmware_updated` |

**Cloud only:** `availability` stays `offline` (it follows the gateway), `battery` and `energy` aren't published, `power` carries `source: cloud`, and no events are sent. On a signed connection without the customer login, the lifetime counters in `energy` are empty.

A retained message is only sent again when something in it changed.

## Payloads

JSON. Every payload has `schema` (1), `ts` (when it was sent, UTC) and, except events, `source`: how the reading came (`signed`, `wifi_fallback`, `wifi_password` or `cloud`, as the **Connection path** sensor). Units and signs are the entities' own: W, kWh, % on the Tesla app's scale; grid `+` is importing, battery `+` is discharging. A value the gateway didn't give is `null`.

**power**
```json
{"solar_w": 3120, "battery_w": -1500, "grid_w": -820, "home_w": 800, "battery_level": 64.0,
 "grid_status": "up", "source": "signed", "schema": 1, "ts": "2026-11-26T09:30:00+00:00"}
```

`grid_status` is the **Grid status** entity's: the cloud's reading while the gateway can't be reached, with cloud readings on.

**battery**: `level`, `soe` (raw state of energy), `full_kwh`, `remaining_kwh`, `usable_kwh` (above the app's 0 %), `backup_hours`, and `packs`: per pack `index`, `full_kwh`, `remaining_kwh`, `temp_max`, `temp_min`.

**energy**: `lifetime` (the lifetime counters, kWh, as the energy sensors), `today`, `flows` (solar to home, grid to battery, …) and `battery_net`.

**settings**: `operation_mode`, `backup_reserve`, `grid_charging`, `grid_export`, `site_limits`, `storm_watch` (with a cloud backup) and `settings_source` (`local`, `cloud` or `mixed`).

**status**: `alert_level`, `alerts` (the active alert codes, as the **Active alerts** sensor: kept through a reading that came without alert data), `network` (the gateway's internet connection), `firmware_version`, `health` (Setup health), `dispatch` (`active`, `power_watts`, `ends`, `freeze`; signed connection only) and `outage`.

**event/alert**: `kind` (`raised` or `cleared`), `alert`, `severity`, `description`. The other events carry the same data as the [Home Assistant events](events.md).

Nothing in the topics or payloads identifies your Powerwall or network: no gateway ID, serial numbers, pack names or addresses.

## Commands

Off by default, with two switches in **Configure → MQTT** (publishing must be on too):

- **Accept setting commands**: `set_mode`, `set_reserve`, `set_grid_charging`, `set_grid_export`.
- **Accept battery control commands** (only with setting commands on, and a **Command secret**): `dispatch`, `freeze`, `charge_to`, `discharge_to`, `resume`, `start_max_backup`, `cancel_max_backup`. Read [Safety](safety.md) first.

Publish a JSON object to `<base>/cmd/<command>`. Each runs the same code as the entity or [action](actions.md) it stands for, so every check and limit applies (largest dispatch power, discharges stop at the backup reserve, a battery level that's too old stops a dispatch, settings need the signed connection or a cloud backup). Going off-grid and site limits aren't offered over MQTT.

| Command | Fields |
|---|---|
| `set_mode` | `mode`: `self_consumption`, `autonomous` or `backup` |
| `set_reserve` | `percent`: 0–100 |
| `set_grid_charging` | `enabled`: `true` or `false` |
| `set_grid_export` | `rule`: `battery_ok`, `pv_only` or `never` |
| `dispatch` | as [`dispatch_battery_power`](actions.md): `power_watts`, `duration_seconds`, optional `min_soc`, `max_soc` |
| `freeze` | as [`freeze_battery`](actions.md#tesla_tedapifreeze_battery): `direction`, `duration_seconds`, optional `max_power_watts`, `min_soc`, `max_soc` |
| `charge_to`, `discharge_to` | as the actions: `target_soc`, `power_watts`, `max_minutes` |
| `resume`, `cancel_max_backup` | none |
| `start_max_backup` | `duration_minutes` |

Optional in every command: `id`, sent back in the answer. The answer goes to `<base>/cmd/result` (not retained):

```json
{"id": "a1", "action": "set_reserve", "ok": false, "error": "invalid_arguments",
 "message": "value must be at most 100 for dictionary value @ data['percent']", "schema": 1, "ts": "…"}
```

`error` is `null` when it worked; otherwise `invalid_json`, `unknown_action`, `not_enabled`, `secret_required` (a battery control command with no secret set), `signature_required`, `unauthorized`, `expired`, `replayed`, `too_many_commands` (these five: see [Signed commands](#signed-commands)), `retained`, `invalid_arguments`, or the reason the integration gives (for example `settings_need_control`).

**Who can send them:** anyone who can publish to your broker. Limit that with the broker's access rules (for example only your Home Assistant and your automation user may publish to `<base>/cmd/#`), and set a **Command secret**. Battery control commands need one: without it they are refused (`secret_required`), with a repair. A retained command is never run: it would run again at every restart.

Without a secret, a command is the JSON object of its fields:
```bash
mosquitto_pub -h <broker> -u <user> -P <password> -t 'tesla_tedapi/powerwall/cmd/set_reserve' \
  -m '{"id": "1", "percent": 30}'
```

### Signed commands

With a **Command secret**, every command, setting commands too, is signed with it; the secret itself is never sent, so reading the command topics doesn't reveal it, and a command read off the broker can't be sent again. Publish to `<base>/cmd/<command>`:

```json
{"ts": 1765540000, "body": "{\"id\":\"1\",\"percent\":30}", "sig": "84b743e9…"}
```

- `body`: the command's fields, with its `id`, as a JSON object in a string.
- `ts`: the time, in whole Unix seconds.
- `sig`: the HMAC-SHA256, with the secret, of the topic, `ts` and `body` joined by newlines (`<base>/cmd/<command>\n<ts>\n<body>`), in hex.

Refused:
- `signature_required`: no `sig` (the `"token": "<secret>"` field of earlier versions is no longer enough).
- `unauthorized`: the signature doesn't match: another secret, a signature made for another command or base topic, or a changed `body` or `ts`.
- `expired`: `ts` is more than 60 seconds from Home Assistant's clock, or from before the integration last started or reloaded. Keep the clocks in sync (NTP), and sign again rather than resend.
- `replayed`: the same signature was already used. To send the same command twice within a second, give each its own `id`.
- `too_many_commands`: more than 512 signed commands within about a minute.

From the command line (with openssl and jq):
```bash
secret='<secret>'
topic='tesla_tedapi/powerwall/cmd/set_reserve'
body='{"id":"1","percent":30}'
ts=$(date +%s)
sig=$(printf '%s\n%s\n%s' "$topic" "$ts" "$body" | openssl dgst -sha256 -hmac "$secret" | awk '{print $NF}')
mosquitto_pub -h <broker> -u <user> -P <password> -t "$topic" \
  -m "$(jq -nc --arg body "$body" --argjson ts "$ts" --arg sig "$sig" '{ts: $ts, body: $body, sig: $sig}')"
```

Python:
```python
import hashlib, hmac, json, time

def signed(topic: str, fields: dict, secret: str) -> str:
    """The payload to publish to topic."""
    body = json.dumps(fields)
    ts = int(time.time())
    sig = hmac.new(secret.encode(), f"{topic}\n{ts}\n{body}".encode(), hashlib.sha256).hexdigest()
    return json.dumps({"ts": ts, "body": body, "sig": sig})
```

Node-RED: a *function* node, with `crypto` added under *Modules* on its *Setup* tab and the secret in an environment variable `TEDAPI_MQTT_SECRET` (on the flow, in its properties), before an *mqtt out* node:
```js
const topic = 'tesla_tedapi/powerwall/cmd/set_reserve';
const body = JSON.stringify({id: msg._msgid, percent: 30});
const ts = Math.floor(Date.now() / 1000);
const sig = crypto.createHmac('sha256', env.get('TEDAPI_MQTT_SECRET'))
    .update(`${topic}\n${ts}\n${body}`).digest('hex');
return {topic, payload: JSON.stringify({ts, body, sig})};
```

To check your own client: with the secret `s3cr€t`, the topic `tesla_tedapi/powerwall/cmd/set_reserve`, `ts` 1765540000 and the body `{"id":"1","percent":30}`, `sig` is `84b743e9b05a053b247fbb500574874f6f5e02391817417d82782c3be06795ab`. The command line, Python and Node.js code above gave that signature, and the integration's tests check that it accepts it.

## Examples

**Mosquitto command line:**
```bash
mosquitto_sub -h <broker> -u <user> -P <password> -t 'tesla_tedapi/powerwall/#' -v
```

**Node-RED:** an *mqtt in* node on `tesla_tedapi/powerwall/power` with output *a parsed JSON object*; `msg.payload.battery_level` is the battery level.

**Telegraf** (to InfluxDB, for Grafana):
```toml
[[inputs.mqtt_consumer]]
  servers = ["tcp://<broker>:1883"]
  topics = ["tesla_tedapi/powerwall/power", "tesla_tedapi/powerwall/battery"]
  data_format = "json"
  json_time_key = "ts"
  json_time_format = "2006-01-02T15:04:05Z07:00"
```

## Notes

- Messages go out through Home Assistant's MQTT client: the broker, credentials and TLS are the MQTT integration's.
- `availability` stays `online` if Home Assistant itself stops without a clean shutdown (the broker's last will is Home Assistant's, not this integration's). Check `ts` to tell a stale message.
- With fast polling at 5 seconds, `power` is sent up to every 5 seconds, and only when it changed.
