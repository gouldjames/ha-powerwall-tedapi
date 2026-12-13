"""Constants for the Tesla Powerwall TEDAPI integration."""
from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any

DOMAIN = "tesla_tedapi"

# Config entry data
CONF_CONNECTION_MODE = "connection_mode"
CONF_GW_PWD = "gw_pwd"
CONF_HOST = "host"
CONF_RSA_KEY_PATH = "rsa_key_path"
CONF_WIFI_HOST = "wifi_host"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_OWNERS_EMAIL = "owners_email"
CONF_OWNERS_AUTHPATH = "owners_authpath"
CONF_SITE_ID = "site_id"

# Options
CONF_RESTORE_EXPORT = "restore_export"
CONF_STATUS_EVENTS = "status_alert_events"
CONF_PROBLEM_MINUTES = "problem_minutes"
CONF_TESLA_TARIFF = "tesla_tariff"
# Diagnostics include the gateway's own configuration (redacted). Off by default.
CONF_DIAGNOSTICS_GATEWAY = "diagnostics_gateway_config"
# One device per Powerwall (and Expansion Pack): the battery packs, fans,
# solar inputs and inverter temperatures of each unit on a device of its own,
# linked to the gateway. Off by default. Changing it reloads the entry.
CONF_UNIT_DEVICES = "unit_devices"
# Fast polling for power, battery level and grid status (seconds; 0 = off:
# everything is read at the polling interval). Changing it reloads the entry.
CONF_POWER_INTERVAL = "power_interval"
MIN_POWER_INTERVAL = 5
MAX_POWER_INTERVAL = 60
# Power and battery level from the cloud backup while the gateway can't be
# reached (off by default: readings then come from Tesla, not the gateway).
CONF_CLOUD_READINGS = "cloud_readings"
CONF_DISPATCH_FLOOR_RESERVE = "dispatch_floor_reserve"
CONF_DISPATCH_MAX_WATTS = "dispatch_max_watts"
# How old the battery level may be for a dispatch to start or renew (minutes;
# 2.9.0). Bounded: during a dispatch the Powerwall ignores its backup reserve,
# and the older the level, the further a dispatch can run past its limits.
CONF_DISPATCH_STALE_MINUTES = "dispatch_stale_minutes"
# A charge dispatch turns Grid charging on if it's off, and off again when it
# ends (2.9.0; off by default: charging from the grid may cost money).
CONF_DISPATCH_GRID_CHARGING = "dispatch_grid_charging"
# Turning it off again after a dispatch is retried this often if it fails.
DISPATCH_GRID_RETRY_SECONDS = 300
DISPATCH_STALE_MINUTES_MIN = 1
DISPATCH_STALE_MINUTES_MAX = 5
# Which cloud backup to use and in what order (one of CLOUD_CHOICES).
CONF_CLOUD_BACKENDS = "cloud_backends"
# MQTT publishing (optional, off by default; 2.9.0): the readings, settings,
# status and events go to Home Assistant's MQTT broker under the base topic.
# Never the DIN, serials or addresses.
CONF_MQTT_PUBLISH = "mqtt_publish"
CONF_MQTT_BASE_TOPIC = "mqtt_base_topic"
DEFAULT_MQTT_BASE_TOPIC = "tesla_tedapi/powerwall"
# Commands over MQTT (<base>/cmd/<action>), each off by default: settings,
# and battery control on top of them; with an optional shared secret.
CONF_MQTT_COMMANDS = "mqtt_commands"
CONF_MQTT_BATTERY_COMMANDS = "mqtt_battery_commands"
CONF_MQTT_SECRET = "mqtt_secret"
# A base topic: segments of letters, digits, "_" and "-", joined by "/".
MQTT_BASE_TOPIC_RE = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*")
MQTT_BASE_TOPIC_MAX = 200


def valid_base_topic(topic: str) -> bool:
    return len(topic) <= MQTT_BASE_TOPIC_MAX and MQTT_BASE_TOPIC_RE.fullmatch(topic) is not None
# Options that take effect without reloading the integration (a reload would
# end a running battery dispatch). Any other change reloads it.
LIVE_OPTIONS = frozenset({
    CONF_SCAN_INTERVAL, CONF_RESTORE_EXPORT, CONF_STATUS_EVENTS, CONF_PROBLEM_MINUTES,
    CONF_DISPATCH_FLOOR_RESERVE, CONF_DISPATCH_MAX_WATTS, CONF_DIAGNOSTICS_GATEWAY, CONF_CLOUD_READINGS,
    CONF_DISPATCH_STALE_MINUTES, CONF_DISPATCH_GRID_CHARGING,
})

# The gateway's network MAC addresses (lower case, no separators), learnt
# from DHCP discovery: only a discovery with one of them is followed to a
# new address. Saved without a reload.
CONF_MACS = "macs"
# SHA-256 of the TLS certificate the gateway presented at its LAN address,
# recorded once per load after a reading whose DIN matched: a gateway seen at
# a new address is followed only if it presents the same one (its password
# is never sent to an address that can't show it's this gateway). Saved
# without a reload.
CONF_GATEWAY_CERT = "gateway_cert"
GATEWAY_CERT_TRIES = 3
# Backup Gateway 1: the customer login takes the full gateway password, not its
# last 5 characters (found from the gateway's DIN at setup).
CONF_FULL_PASSWORD_LOGIN = "full_password_login"
# The gateway's local customer login password, when it differs from the
# sticker password (an owner or installer changed it). Empty: derived from the
# sticker password (its last 5 characters, or all of it).
CONF_CUSTOMER_PASSWORD = "customer_password"
# False: the signed connection never logs in as the customer (2.10.0, #23),
# for a gateway that refuses the login. It then runs on the key and the
# gateway's DIN alone, and the gateway doesn't give its energy counters.
# Not saved while the login is used.
CONF_CUSTOMER_LOGIN = "customer_login"
# Cloud backups: a Tesla account signed in here (Owner API), or a Fleet API
# sign-in made here (Tesla Fleet with the user's own developer app, or
# Teslemetry).
BACKEND_OWNER = "owner_api"
BACKEND_FLEET = "tesla_fleet"
# The Fleet API sign-in, in the entry data. A Tesla Fleet sign-in also keeps
# "auth_implementation" and "token" (Home Assistant's OAuth2 keys).
CONF_FLEET_PROVIDER = "fleet_provider"
CONF_FLEET_SITE_ID = "fleet_site_id"
CONF_FLEET_SERVER = "fleet_server"
CONF_FLEET_TOKEN = "fleet_token"  # Teslemetry access token
CONF_OAUTH_IMPLEMENTATION = "auth_implementation"
CONF_OAUTH_TOKEN = "token"
PROVIDER_TESLA_FLEET = "tesla_fleet"
PROVIDER_TESLEMETRY = "teslemetry"
FLEET_DATA_KEYS = (CONF_FLEET_PROVIDER, CONF_FLEET_SITE_ID, CONF_FLEET_SERVER, CONF_FLEET_TOKEN,
                   CONF_OAUTH_IMPLEMENTATION, CONF_OAUTH_TOKEN)
CLOUD_NONE = "none"
CLOUD_FLEET_FIRST = "fleet_then_owner"
CLOUD_OWNER_FIRST = "owner_then_fleet"
CLOUD_CHOICES: dict[str, tuple[str, ...]] = {
    CLOUD_NONE: (),
    BACKEND_OWNER: (BACKEND_OWNER,),
    BACKEND_FLEET: (BACKEND_FLEET,),
    CLOUD_FLEET_FIRST: (BACKEND_FLEET, BACKEND_OWNER),
    CLOUD_OWNER_FIRST: (BACKEND_OWNER, BACKEND_FLEET),
}
# After linking or unlinking a Tesla account here: the choice that keeps the
# other backup and adds or drops the Owner API.
CLOUD_WITH_OWNER = {CLOUD_NONE: BACKEND_OWNER, BACKEND_FLEET: CLOUD_FLEET_FIRST}
CLOUD_WITHOUT_OWNER = {BACKEND_OWNER: CLOUD_NONE, CLOUD_FLEET_FIRST: BACKEND_FLEET,
                       CLOUD_OWNER_FIRST: BACKEND_FLEET}
CLOUD_WITH_FLEET = {CLOUD_NONE: BACKEND_FLEET, BACKEND_OWNER: CLOUD_OWNER_FIRST}
CLOUD_WITHOUT_FLEET = {BACKEND_FLEET: CLOUD_NONE, CLOUD_FLEET_FIRST: BACKEND_OWNER,
                       CLOUD_OWNER_FIRST: BACKEND_OWNER}


def cloud_choice(data: Mapping[str, Any], options: Mapping[str, Any]) -> str:
    """The cloud backup choice. Without one, a Tesla account linked here is
    the backup (as before 2.3)."""
    return options.get(CONF_CLOUD_BACKENDS) or (BACKEND_OWNER if data.get(CONF_OWNERS_EMAIL) else CLOUD_NONE)


# Connection modes
MODE_WIFI = "wifi"
MODE_V1R = "v1r"
# No local connection (2.10.0): readings and settings through Tesla's cloud
# only, for a Powerwall Home Assistant can't reach on the network.
MODE_CLOUD = "cloud"
# Reconfigure: stop using the local connection of an entry with a sign-in.
CONF_CLOUD_ONLY = "cloud_only"

# How the latest reading reached Home Assistant (the Connection path sensor):
# the signed connection, its Wi-Fi fallback address, the Wi-Fi password
# connection (also read-only while the gateway refuses the key), only the
# cloud backup (the gateway can't be reached), or nothing.
PATH_SIGNED = "signed"
PATH_WIFI_FALLBACK = "wifi_fallback"
PATH_WIFI_PASSWORD = "wifi_password"
PATH_CLOUD = "cloud"
PATH_NONE = "none"
CONNECTION_PATHS = [PATH_SIGNED, PATH_WIFI_FALLBACK, PATH_WIFI_PASSWORD, PATH_CLOUD, PATH_NONE]

# Defaults
DEFAULT_HOST_WIFI = "192.168.91.1"
DEFAULT_SCAN_INTERVAL = 30
DEFAULT_PROBLEM_MINUTES = 10
MIN_SCAN_INTERVAL = 10
MAX_SCAN_INTERVAL = 300
# Folder under the HA config dir that holds the RSA key and the Tesla login
# cache written by the setup wizard.
STORAGE_FOLDER = "tesla_tedapi"
RSA_KEY_FILE = "tedapi_rsa_private.pem"
RSA_PUBLIC_KEY_FILE = "tedapi_rsa_public.der"
# Another key in the same folder (a new key registered later, or an uploaded
# key that differs from the one already there): named after the start of its
# fingerprint, so no key file is ever written over.
RSA_KEY_FILE_FORMAT = "tedapi_rsa_private_{}.pem"
RSA_PUBLIC_KEY_FILE_FORMAT = "tedapi_rsa_public_{}.der"
KEY_NAME_LENGTH = 12
# The Owner API token cache and site pin, in the entry's folder (the files
# pypowerwall's cloud mode uses, kept so an update needs no new sign-in).
AUTH_FILE = ".pypowerwall.auth"
SITE_FILE = ".pypowerwall.site"

# Operation modes: API value -> option key (translated in strings.json)
OPERATION_MODES = ("self_consumption", "backup", "autonomous")

# Grid export modes: API value -> option key
GRID_EXPORT_MODES = ("battery_ok", "pv_only", "never")
# The gateway sometimes drops settings from its own config (seen hourly on
# Powerwall 3 firmware 26.x while the Tesla cloud keeps them). Setting key ->
# (site_info field, the value the client reports while the field is missing).
DROPPABLE_SETTINGS = {
    "grid_export": ("customer_preferred_export_rule", "battery_ok"),
    "grid_charging": ("disallow_charge_from_grid_with_solar_installed", True),
}
# Experimental: Tesla's on-grid solar curtailment flag in the gateway's site_info.
SOLAR_CURTAILMENT_KEY = "on_grid_solar_curtailment_enabled"
# A restore of each setting is written at most this often.
RESTORE_MIN_SECONDS = 120

# Cloud reads of settings are cached this long (Owner API rate limits).
CLOUD_CACHE_SECONDS = 300
# The cloud backup is otherwise idle while the gateway answers. It is read this
# often so a sign-in that stopped working shows up (and the token is refreshed)
# before the backup is needed; a failed check is retried sooner.
CLOUD_CHECK_SECONDS = 3600
CLOUD_RETRY_SECONDS = 600
# A change made through a cloud backup is read back: first after this long
# (Tesla takes about a minute to pass it to the gateway), and for at most
# CLOUD_VERIFY_TIMEOUT_SECONDS before a different value is reported.
CLOUD_VERIFY_SECONDS = 60
CLOUD_VERIFY_TIMEOUT_SECONDS = 300
# Tesla's cloud caps the backup reserve it sets (80 % since 2026-10).
CLOUD_RESERVE_CAP = 80
# The Owner API access token (8 hours) is renewed when it has less than this
# left at a cloud read, before Tesla answers HTTP 401 for it. More than
# CLOUD_CHECK_SECONDS, so the hourly check renews it in time; a failed renewal
# is tried again after OWNER_RENEW_RETRY_SECONDS (the refresh on HTTP 401
# stays as the fallback).
OWNER_RENEW_SECONDS = 4500
OWNER_RENEW_RETRY_SECONDS = 300
# Storm Watch and other cloud-only values from the Owner API are read this
# often (two Tesla calls); Tesla Fleet's are read from its data every poll.
OWNER_EXTRAS_SECONDS = 1800
# The site's live status from the cloud (Wall Connectors; power and battery
# level while the gateway can't be reached) is read at most this often. Only
# read when one of the two needs it. The Owner API is rate limited.
CLOUD_LIVE_SECONDS_FLEET = 60
CLOUD_LIVE_SECONDS_OWNER = 300
# A backend read only for the grid state (the one before it had none) whose
# sample had none either is read again this often: with the site offline to
# Tesla too, it would otherwise be one more call every poll for nothing.
CLOUD_GRID_RETRY_SECONDS = 600
# Tesla tariff (cloud, optional): read every 6 hours.
TARIFF_SECONDS = 6 * 3600
# After a write, the tariff is read back after these waits (at 0, 1, 3, 7, 15
# and 25 s): Tesla takes a while to show a new tariff.
TARIFF_READBACK_WAITS = (0, 1, 2, 4, 8, 10)
# The Owner API may show a new tariff only after up to 30 minutes: a write it
# hasn't shown yet is pending, and checked again this long after.
TARIFF_PENDING_SECONDS = 35 * 60
# read_back "once" (for scheduled writes): one read after this wait.
TARIFF_READBACK_ONCE_SECONDS = 15
TARIFF_READ_BACK_MODES = ("full", "once", "none")
# Unconfirmed writes kept for the pending check (the oldest are dropped).
TARIFF_PENDING_MAX = 8
# Backup events (Storm Watch, manual backup) are read from the gateway this
# often, and right after one is started or cancelled here.
BACKUP_EVENTS_SECONDS = 300
MAX_BACKUP_MAX_MINUTES = 2880
# How long the Start max backup button holds the battery full (24 hours).
MAX_BACKUP_BUTTON_MINUTES = 1440
# Consecutive failures before asking the user to sign in or re-register.
CLOUD_AUTH_FAILURES = 3
KEY_REFUSED_POLLS = 10
# Reauth data flag: started because the gateway refuses the key (the password
# still works), so the reauthentication says so and offers a new key first.
REAUTH_KEY_REFUSED = "key_refused"
PASSWORD_REFUSED_POLLS = 3
# A lifetime energy counter that reads lower than before is a glitch, unless
# it stays lower for this many readings in a row: then the counter was reset
# (a gateway replaced or reset) and the new value is taken.
ENERGY_RESET_POLLS = 10
# Only a reading below this share of the last one can be a reset, as in Home
# Assistant's statistics. A smaller dip (seen on a Powerwall 2, and on a
# Powerwall 3 after a firmware update) is held: the last value stays until
# the counter passes it again.
ENERGY_RESET_FRACTION = 0.9

# Battery dispatch
# Battery dispatch power ceiling (W) for actions and the Largest dispatch power
# option. Within it the gateway decides: one Powerwall 3 refuses more than
# 10,000 W (status code 11); systems with several can do more.
DISPATCH_MAX_WATTS = 30000
# Largest dispatch power until the user sets it: what one Powerwall 3 accepts.
DISPATCH_DEFAULT_WATTS = 10000
DISPATCH_MAX_SECONDS = 86400
# Each command to the Powerwall covers at most this long and is renewed while a
# session runs, so the battery returns to normal within this time if Home
# Assistant stops or hangs (2.9.0: 2 minutes, was 5). Renewed often enough that
# DISPATCH_MAX_FAILURES renewals in a row can fail before the last command
# runs out.
DISPATCH_CHUNK_SECONDS = 120
DISPATCH_RENEW_SECONDS = 30
DISPATCH_MAX_FAILURES = 3
# The gateway's status code for a command its firmware doesn't let this key
# send (permission denied): battery dispatch and resume on Powerwall 3
# firmware 27.2.0 (#52).
GATEWAY_NOT_GRANTED = 7
# A dispatch is only renewed while the battery level is fresher than this (s),
# or than 2.5 polling intervals if that's longer: its limits are checked
# against it. Once the last command has run out (DISPATCH_CHUNK_SECONDS
# later), the session ends.
DISPATCH_STALE_SECONDS = 120
DISPATCH_STALE_POLLS = 2.5
# Before a dispatch stops renewing (or refuses to start) on a battery level
# that's too old: one extra read of the level, given at most this long (s).
DISPATCH_FRESH_READ_SECONDS = 20
# A freeze (freeze_battery, 2.9.0) runs the battery one way only, at the power
# the readings call for: charge_only charges from solar the home doesn't use,
# discharge_only covers what the home uses beyond solar. A reading that moves
# that power by at least this much (W) sends a new command at once; smaller
# changes wait for the next renewal.
FREEZE_DIRECTIONS = ("charge_only", "discharge_only")
FREEZE_STEP_WATTS = 100

EVENT_DISPATCH_ENDED = f"{DOMAIN}_dispatch_ended"

# Go off-grid: the longest run, how long to wait for the grid contactor to
# move after a command (it takes about 30 s), and how often to look meanwhile.
OFF_GRID_MAX_MINUTES = 1440
# The Go off-grid button: reconnect after this long, or when the battery
# falls to this level (the backup reserve, if that is higher). A press at
# or below that level is refused.
OFF_GRID_BUTTON_MINUTES = 60
OFF_GRID_BUTTON_MIN_SOC = 30
CONTACTOR_WAIT_SECONDS = 90
CONTACTOR_POLL_SECONDS = 5
# An automatic reconnect that fails is tried again this often.
RECONNECT_RETRY_SECONDS = 60
# An off-grid run is checked this often, besides after each poll, so a
# reconnect is retried and a missing reading noticed while polls fail.
OFF_GRID_CHECK_SECONDS = 60
# How old the battery level may be (or 3 polling intervals, if longer) for
# an off-grid run with a reconnect level to start or go on: past it, the
# level can't be checked and the run reconnects rather than drain unseen.
OFF_GRID_STALE_SECONDS = 600
OFF_GRID_STALE_POLLS = 3
# Off-grid as last-resort solar curtailment (go_off_grid with curtailment,
# 2.9.0): such runs stop at this battery level (or the backup reserve, if
# higher) unless min_soc is given, add up to at most this many minutes a day
# (local time) unless daily_limit_minutes is given, and end at midnight.
OFF_GRID_CURTAIL_MIN_SOC = 40
OFF_GRID_CURTAIL_DAILY_MINUTES = 360
EVENT_OFF_GRID_ENDED = f"{DOMAIN}_off_grid_ended"
# A grid outage started or ended (not an off-grid run started here).
EVENT_GRID_OUTAGE = f"{DOMAIN}_grid_outage"
# The gateway reported a new firmware version.
EVENT_FIRMWARE_UPDATED = f"{DOMAIN}_firmware_updated"

SERVICE_DISPATCH = "dispatch_battery_power"
SERVICE_RESUME = "resume_battery_operation"
SERVICE_GET_TARIFF = "get_tariff"
SERVICE_SET_TARIFF = "set_tariff"
SERVICE_IMPORT_BATTERY_HISTORY = "import_battery_history"
ATTR_SOURCE_CHARGED = "source_charged"
ATTR_SOURCE_DISCHARGED = "source_discharged"
ATTR_TOU_SETTINGS = "tou_settings"
ATTR_DRY_RUN = "dry_run"
ATTR_NET = "net"
ATTR_READ_BACK = "read_back"
ATTR_ONLY_IF_CHANGED = "only_if_changed"
SERVICE_CHARGE_TO = "charge_to"
SERVICE_DISCHARGE_TO = "discharge_to"
SERVICE_START_MAX_BACKUP = "start_max_backup"
SERVICE_CANCEL_MAX_BACKUP = "cancel_max_backup"
SERVICE_GO_OFF_GRID = "go_off_grid"
SERVICE_RECONNECT_GRID = "reconnect_grid"
SERVICE_SET_SITE_LIMIT = "set_site_limit"
SERVICE_DELAY_CALIBRATION = "delay_battery_calibration"
SERVICE_REMOVE_KEY = "remove_registered_key"
SERVICE_FREEZE = "freeze_battery"
ATTR_DIRECTION = "direction"
ATTR_LIMIT_KW = "limit_kw"
# Largest site limit the set_site_limit action and the limit numbers take.
SITE_LIMIT_MAX_KW = 10000
ATTR_DELAY_HOURS = "delay_hours"
ATTR_FINGERPRINT = "fingerprint"
# The longest calibration delay the action sends (hours). The gateway's own
# limit isn't documented.
CALIBRATION_DELAY_MAX_HOURS = 168
# How long the Delay battery calibration button postpones it.
CALIBRATION_BUTTON_HOURS = 24

ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_POWER_WATTS = "power_watts"
ATTR_MAX_POWER_WATTS = "max_power_watts"
ATTR_DURATION_SECONDS = "duration_seconds"
ATTR_MIN_SOC = "min_soc"
ATTR_MAX_SOC = "max_soc"
ATTR_DURATION_MINUTES = "duration_minutes"
ATTR_CONFIRM = "confirm"
ATTR_CURTAILMENT = "curtailment"
ATTR_DAILY_LIMIT_MINUTES = "daily_limit_minutes"
ATTR_CURTAILMENT_ONLY = "curtailment_only"
ATTR_TARGET_SOC = "target_soc"
ATTR_MAX_MINUTES = "max_minutes"


# The bottom of the battery (% of full) that the Tesla app hides: the
# Powerwall keeps it to stay awake and restart solar, so it can't be used,
# even in an outage.
APP_HIDDEN_PCT = 5


def app_soc(raw: float | None) -> float | None:
    """Convert the gateway's state of energy to the Tesla app scale.

    The app hides the bottom 5 %: app = (raw - 5) / 0.95.
    """
    if raw is None:
        return None
    return round(max(0.0, min(100.0, (raw - APP_HIDDEN_PCT) / (1 - APP_HIDDEN_PCT / 100))), 1)
