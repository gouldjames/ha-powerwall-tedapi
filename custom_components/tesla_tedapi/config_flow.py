"""Config flow for the Tesla Powerwall TEDAPI integration.

Order: find the gateway (typed, network scan or DHCP discovery) -> gateway
password, checked at once -> how to connect:
  * Register a new key (recommended): Tesla sign-in (Owner API, Tesla Fleet
    or Teslemetry) -> key registration -> physical confirmation, detected
    automatically -> signed (v1r) connection.
  * Upload a key that is already registered: signed connection, optional Tesla
    sign-in for the cloud backup.
  * Wi-Fi password only: monitoring over the Powerwall's own Wi-Fi network,
    optional Tesla sign-in so settings can be changed through the cloud.
Reauth offers a new password, a new registration or a key upload. A Fleet API
sign-in made after setup also runs as a reauth: Tesla Fleet's OAuth can only
finish in a config flow."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from functools import partial
import hmac
import logging
import os
from typing import TYPE_CHECKING, Any

from aiopytedapi import CustomerLoginRequiredError, KeyNotAuthorizedError
from aiopytedapi.scan import scan
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import config_entry_oauth2_flow, issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    FileSelector,
    FileSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

if TYPE_CHECKING:
    from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from . import client, fleet, gateway, tesla_cloud
from .const import (
    BACKEND_FLEET,
    BACKEND_OWNER,
    CLOUD_CHOICES,
    CLOUD_NONE,
    CLOUD_WITH_FLEET,
    CLOUD_WITH_OWNER,
    CLOUD_WITHOUT_FLEET,
    CLOUD_WITHOUT_OWNER,
    CONF_CLOUD_BACKENDS,
    CONF_CLOUD_ONLY,
    CONF_CLOUD_READINGS,
    CONF_CONNECTION_MODE,
    CONF_CUSTOMER_LOGIN,
    CONF_CUSTOMER_PASSWORD,
    CONF_DIAGNOSTICS_GATEWAY,
    CONF_DISPATCH_FLOOR_RESERVE,
    CONF_DISPATCH_GRID_CHARGING,
    CONF_DISPATCH_MAX_WATTS,
    CONF_DISPATCH_STALE_MINUTES,
    CONF_FLEET_PROVIDER,
    CONF_FLEET_SERVER,
    CONF_FLEET_SITE_ID,
    CONF_FLEET_TOKEN,
    CONF_FULL_PASSWORD_LOGIN,
    CONF_GATEWAY_CERT,
    CONF_GW_PWD,
    CONF_HOST,
    CONF_MACS,
    CONF_MQTT_BASE_TOPIC,
    CONF_MQTT_BATTERY_COMMANDS,
    CONF_MQTT_COMMANDS,
    CONF_MQTT_PUBLISH,
    CONF_MQTT_SECRET,
    CONF_OWNERS_AUTHPATH,
    CONF_OWNERS_EMAIL,
    CONF_POWER_INTERVAL,
    CONF_PROBLEM_MINUTES,
    CONF_RESTORE_EXPORT,
    CONF_RSA_KEY_PATH,
    CONF_SCAN_INTERVAL,
    CONF_SITE_ID,
    CONF_STATUS_EVENTS,
    CONF_TESLA_TARIFF,
    CONF_UNIT_DEVICES,
    CONF_WIFI_HOST,
    DEFAULT_HOST_WIFI,
    DEFAULT_MQTT_BASE_TOPIC,
    DEFAULT_PROBLEM_MINUTES,
    DEFAULT_SCAN_INTERVAL,
    DISPATCH_DEFAULT_WATTS,
    DISPATCH_MAX_WATTS,
    DISPATCH_STALE_MINUTES_MAX,
    DISPATCH_STALE_MINUTES_MIN,
    DISPATCH_STALE_SECONDS,
    DOMAIN,
    FLEET_DATA_KEYS,
    MAX_POWER_INTERVAL,
    MAX_SCAN_INTERVAL,
    MIN_POWER_INTERVAL,
    MIN_SCAN_INTERVAL,
    MODE_CLOUD,
    MODE_V1R,
    MODE_WIFI,
    PROVIDER_TESLA_FLEET,
    PROVIDER_TESLEMETRY,
    REAUTH_KEY_REFUSED,
    STORAGE_FOLDER,
    cloud_choice,
    valid_base_topic,
)
from .privacy import scrub

_LOGGER = logging.getLogger(__name__)

CONF_CALLBACK = "callback"
CONF_CLOUD = "cloud_backup"
CONF_SITE = "site"
CONF_KEY_FILE = "key_file"
CONF_FOUND = "found"
# The forms' tick box for a signed connection without the customer login
# (saved as CONF_CUSTOMER_LOGIN: False), and the gateway's DIN when asked for.
CONF_NO_CUSTOMER_LOGIN = "no_customer_login"
CONF_DIN = "din"
CONF_BACKUP = "backup"
CONF_ACCESS_TOKEN = "access_token"
MANUAL = "manual"
# Sections of the Settings form (strings.json: options.step.settings.sections).
# "advanced_no_cloud" is the Advanced section without a cloud backup: its
# description says how to get the cloud-only options.
SETTINGS_SECTIONS = ("general", "alerts", "dispatch", "advanced", "advanced_no_cloud")

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
KEY_FILE = FileSelector(FileSelectorConfig(accept=".pem,.key,.txt"))

# Automatic key confirmation: check this often, for this long.
VERIFY_POLL_SECONDS = 10
# Reauth data flag: a new key was asked for in the options, nothing failed.
NEW_KEY = "new_key"
# The reauth connection check failed: what next.
CONF_NEXT = "next"
RETRY = "retry"
START_OVER = "start_over"
# Placeholders for links (translations can't hold URLs themselves).
LINKS = {
    "docs_url": "https://github.com/gouldjames/ha-powerwall-tedapi-fork/blob/main/docs/setup.md"
                "#registering-with-the-fleet-api-developers",
    "console_url": "https://teslemetry.com/console",
}
# Reauth data flag: sign in to the Fleet API (from the options or a repair).
FLEET_SIGNIN = "fleet_signin"
VERIFY_WINDOW_SECONDS = 600


def _register_failure(err: Exception) -> str:
    """Abort reason for a failed key registration, by its likely cause."""
    status = getattr(err, "status", None)
    if isinstance(err, fleet.FleetUnavailable):
        return "register_fleet_unavailable"
    if isinstance(err, fleet.FleetNotRegistered):
        return "fleet_not_registered"
    if isinstance(err, (tesla_cloud.TeslaAuthError, fleet.FleetAuthError)):
        return "register_token_refused"
    if isinstance(err, fleet.FleetTimeout):
        return "register_unreachable"
    if status == 404:
        return "register_wrong_site"
    if status in (408, 502, 503, 504) or "offline" in str(err).lower() or "timeout" in str(err).lower():
        return "register_unreachable"
    return "register_failed"


class CannotConnect(Exception):
    """The gateway did not answer."""


class WifiPasswordRefused(CannotConnect):
    """Password only: the gateway answered but refused the password. Either
    the password is wrong, or this is its home-network address, where the
    gateway doesn't accept the password alone."""


class LoginRequired(Exception):
    """The gateway answers a signed connection without the customer login
    with "log in first"."""


class KeyNotAccepted(Exception):
    """The gateway answered but not over signed v1r (key not verified)."""


class InvalidRsaKey(Exception):
    """The key file is missing or unreadable."""


class PasswordRequired(Exception):
    """Signed (v1r) access needs the gateway password."""


def _probe(hass: HomeAssistant, mode: str, host: str, gw_pwd: str, rsa_key_path: str, *,
           full_login: bool = False, customer_pwd: str = "", customer_login: bool = True,
           din: str = "") -> str:
    """Connect like the integration does and return the gateway DIN.

    customer_login=False (signed, #23): no login, with the DIN given. The
    client then doesn't ask the gateway for its DIN, so the check is a read
    of the gateway's config. Requests are signed for that DIN: an answer
    means the key is accepted and the DIN is this gateway's."""
    no_login = mode == MODE_V1R and not customer_login
    if not gw_pwd and not no_login:
        # The signed connection logs in to the gateway with the password's
        # last 5 characters before using the key; without it v1r cannot start.
        raise PasswordRequired
    if mode == MODE_V1R and not os.path.isfile(rsa_key_path):
        raise InvalidRsaKey(rsa_key_path)
    # The same arguments as polling uses, without the Wi-Fi fallback: this
    # check is about the gateway address itself.
    kwargs = client.local_kwargs(mode, host, gw_pwd, rsa_key_path, full_login=full_login,
                                 fallback=False, customer_pwd=customer_pwd, customer_login=customer_login,
                                 din=din)
    try:
        pw = client.LocalPowerwall(hass, **kwargs)
        if no_login:
            config = pw.get_config()
            if not isinstance(config, dict) or not config:
                raise CannotConnect("no config")
            return din
        # The DIN comes from the gateway's config, read with the key.
        din = pw.din()
    except CannotConnect:
        raise
    except KeyNotAuthorizedError as err:
        raise KeyNotAccepted from err
    except CustomerLoginRequiredError as err:
        raise LoginRequired from err
    except Exception as err:  # noqa: BLE001
        _raise_if_refused(mode, host)
        raise CannotConnect(str(err)) from err
    if not din:
        if mode == MODE_V1R:
            raise KeyNotAccepted
        _raise_if_refused(mode, host)
        raise CannotConnect("no DIN")
    return din


def _raise_if_refused(mode: str, host: str) -> None:
    """Password only: tell a refused password from no answer."""
    if mode == MODE_WIFI and gateway.answers(host):
        raise WifiPasswordRefused


def _check_gateway(host: str, gw_pwd: str, customer_pwd: str = "") -> tuple[str | None, bool]:
    """Password check (customer login): the DIN, if the firmware gives it, and
    whether this gateway takes the full password (a Backup Gateway 1, or one
    that refuses the last 5 characters and takes the full password). A
    customer password the owner set is tried as it is, and only that."""
    if customer_pwd:
        try:
            return gateway.din(host, customer_pwd, True), False
        except gateway.GatewayPasswordRejected as err:
            _LOGGER.debug("The gateway at %s refused the customer password (%s): part number %s",
                          host, str(err) or "refused", gateway.part_number(host) or "not reported")
            raise
    full = gateway.full_password_login(host)
    try:
        return gateway.din_any(host, gw_pwd, full)
    except gateway.GatewayPasswordRejected as err:
        # Enough to tell a changed customer password from a gateway that
        # wants another form of it; never the password or the whole DIN.
        _LOGGER.debug("The gateway at %s refused the password (%s): part number %s, %d characters given",
                      host, str(err) or "refused", gateway.part_number(host) or "not reported", len(gw_pwd.strip()))
        raise


def _wifi_only_din(host: str, gw_pwd: str) -> str | None:
    """After the customer login was refused: whether this address is the
    Powerwall's own Wi-Fi and takes the gateway password there, which needs
    no customer login (#23: a customer password changed by an installer and
    not known). Returns the DIN; raises like gateway.wifi_din."""
    din = gateway.wifi_din(host, gw_pwd)
    _LOGGER.debug("The customer login was refused, but %s takes the gateway password over the "
                  "Powerwall's Wi-Fi: offering the Wi-Fi password connection", host)
    return din


def _wifi_password_refused(wifi_host: str, host: str, gw_pwd: str, customer_pwd: str,
                           no_login: bool = False) -> bool:
    """With a customer password set, or without the customer login, the
    gateway (sticker) password is used only over the Powerwall's own Wi-Fi,
    so the customer login doesn't check it. Check it at the Wi-Fi fallback
    address when one is entered and answers; one that doesn't answer now
    can't be checked (its repair covers that later)."""
    if not ((customer_pwd or (no_login and gw_pwd)) and wifi_host and wifi_host != host):
        return False
    try:
        gateway.check_wifi_password(wifi_host, gw_pwd)
    except gateway.GatewayPasswordRejected:
        _LOGGER.debug("The Wi-Fi fallback address %s refused the gateway password", wifi_host)
        return True
    except gateway.GatewayUnreachable as err:
        _LOGGER.debug("The gateway password can't be checked at the Wi-Fi fallback address %s: %s",
                      wifi_host, err)
    return False


def _login_refused(host: str, gw_pwd: str, customer_pwd: str) -> dict[str, str] | None:
    """After a failed signed check in Reconfigure: the error for a customer
    login the gateway refuses or has locked, or None (another cause)."""
    try:
        _check_gateway(host, gw_pwd, customer_pwd)
    except (gateway.GatewayPasswordRejected, gateway.GatewayLocked) as err:
        return _password_errors(err, customer_pwd)
    except gateway.GatewayUnreachable:
        return None
    return None


def _login_mode(host: str, gw_pwd: str) -> bool:
    """Whether the customer login takes the full password, for Reconfigure. A
    refused password or no answer is left to the connection check that
    follows, which reports it."""
    full = gateway.full_password_login(host)
    if not gw_pwd:
        return full
    try:
        return gateway.login_any(host, gw_pwd, full)[1]
    except (gateway.GatewayUnreachable, gateway.GatewayPasswordRejected):
        return full


async def _scan(hass: HomeAssistant) -> list[dict[str, str]]:
    """The gateways on Home Assistant's own network (its /24)."""
    return [found.to_dict() for found in await scan(async_get_clientsession(hass), timeout=1.0)]


def _store_key(hass: HomeAssistant, file_id: str, folder: str) -> str:
    """Check the uploaded key and copy it into the integration folder (0600).

    A key file already there is never written over: an entry may be using it,
    and this key isn't checked against the Powerwall yet. The same key again
    is that file; a different key gets a file of its own."""
    from cryptography.hazmat.primitives import serialization  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: PLC0415
    from homeassistant.components.file_upload import process_uploaded_file  # noqa: PLC0415

    with process_uploaded_file(hass, file_id) as path:
        pem = path.read_bytes()
    try:
        key = serialization.load_pem_private_key(pem, password=None)
    except (ValueError, TypeError) as err:
        raise InvalidRsaKey("not a PEM private key") from err
    if not isinstance(key, rsa.RSAPrivateKey):
        raise InvalidRsaKey("not an RSA key")
    os.makedirs(folder, exist_ok=True)
    public_der = tesla_cloud.public_der_of(key)
    target = tesla_cloud.key_paths(folder)[0]
    if os.path.isfile(target):
        try:
            with open(target, "rb") as f:
                same = tesla_cloud.public_der_of(
                    serialization.load_pem_private_key(f.read(), password=None)) == public_der
        except (OSError, ValueError, TypeError, AttributeError):
            same = False  # unreadable: leave it alone all the same
        if same:
            return target
        target = tesla_cloud.key_paths(folder, public_der)[0]
    tesla_cloud.write_private_key(target, pem)
    return target


def _gateway_errors(err: Exception) -> dict[str, str]:
    if isinstance(err, gateway.GatewayLocked):
        return {"base": "gateway_locked"}
    if isinstance(err, gateway.GatewayDefaultPasswordRefused):
        return {CONF_GW_PWD: "default_password_refused"}
    if isinstance(err, gateway.GatewayPasswordRejected):
        return {CONF_GW_PWD: "invalid_gw_pwd"}
    if isinstance(err, PasswordRequired):
        return {CONF_GW_PWD: "password_required"}
    if isinstance(err, InvalidRsaKey):
        return {"base": "invalid_rsa_key"}
    if isinstance(err, KeyNotAccepted):
        return {"base": "key_not_accepted"}
    if isinstance(err, LoginRequired):
        return {"base": "customer_login_required"}
    if isinstance(err, WifiPasswordRefused):
        return {"base": "wifi_password_refused"}
    return {"base": "cannot_connect"}


def _password_errors(err: Exception, customer_pwd: str) -> dict[str, str]:
    """A refused customer password is shown at its own field."""
    if customer_pwd and isinstance(err, gateway.GatewayDefaultPasswordRefused):
        return {CONF_CUSTOMER_PASSWORD: "default_password_refused"}
    if customer_pwd and isinstance(err, gateway.GatewayPasswordRejected):
        return {CONF_CUSTOMER_PASSWORD: "invalid_customer_pwd"}
    return _gateway_errors(err)


_REGISTER_ERRORS = (tesla_cloud.TeslaCloudError, fleet.FleetUnavailable, fleet.FleetError, fleet.FleetTimeout)


def _options_with_fleet(entry: ConfigEntry) -> dict[str, Any]:
    """The options once the entry has a Fleet API sign-in: the cloud backup
    choice gains the Fleet API (an existing choice with it is kept)."""
    options = dict(entry.options)
    choice = cloud_choice(entry.data, entry.options)
    options[CONF_CLOUD_BACKENDS] = CLOUD_WITH_FLEET.get(choice, choice)
    return options


def _options_with_owner(entry: ConfigEntry) -> dict[str, Any]:
    """The options once the entry has a Tesla account linked here: the cloud
    backup choice gains the Owner API (an existing choice with it is kept)."""
    options = dict(entry.options)
    choice = cloud_choice(entry.data, entry.options)
    options[CONF_CLOUD_BACKENDS] = CLOUD_WITH_OWNER.get(choice, choice)
    return options


def _cloud_usable(entry: ConfigEntry) -> bool:
    """The entry has a cloud backup with its sign-in: what cloud only runs on."""
    names = CLOUD_CHOICES.get(cloud_choice(entry.data, entry.options), ())
    return (BACKEND_OWNER in names and bool(entry.data.get(CONF_OWNERS_EMAIL))) or (
        BACKEND_FLEET in names and fleet.signed_in(entry.data))


def _mac(value: str) -> str:
    return value.replace(":", "").replace("-", "").lower()


@callback
def _remember_mac(hass: HomeAssistant, entry: ConfigEntry, mac: str) -> None:
    """Add a MAC to the entry's known gateway MACs (no reload)."""
    macs = list(entry.data.get(CONF_MACS) or [])
    if mac and mac not in macs:
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_MACS: [*macs, mac]})


async def _async_forget_signin(hass: HomeAssistant, entry_id: str | None, email: str, authpath: str) -> None:
    """Remove a Tesla account's saved tokens from the token cache, keeping an
    account another entry uses. Only in this integration's own folder, where
    setup saves them: a cache elsewhere (an entry from an older version) may be
    shared with other integrations that use pypowerwall. entry_id: the entry
    the sign-in belongs to (None in setup, before there is one)."""
    if not (email and authpath) or not tesla_cloud.same_folder(authpath, hass.config.path(STORAGE_FOLDER)):
        return
    others = [(entry.data.get(CONF_OWNERS_AUTHPATH) or hass.config.config_dir, entry.data[CONF_OWNERS_EMAIL])
              for entry in hass.config_entries.async_entries(DOMAIN)
              if entry.entry_id != entry_id and entry.data.get(CONF_OWNERS_EMAIL)]
    try:
        removed = await hass.async_add_executor_job(tesla_cloud.forget_account, authpath, email, others)
    except OSError as err:
        _LOGGER.warning("The Tesla sign-in's saved tokens couldn't be removed: %s", scrub(err))
        return
    if removed:
        _LOGGER.info("The Tesla sign-in's saved tokens were removed")


class TeslaLoginMixin:
    """Tesla sign-in (pasted callback URL) and site choice, shared by the
    config flow, the options flow and the cloud sign-in repair."""

    hass: HomeAssistant
    _login: tesla_cloud.LoginStart | None
    _token: dict[str, Any] | None
    _email: str
    _sites: list[tesla_cloud.EnergySite]
    _din: str | None

    def _init_login(self) -> None:
        self._login = None
        self._token = None
        self._email = ""
        self._sites = []

    @property
    def _folder(self) -> str:
        return self.hass.config.path(STORAGE_FOLDER)

    async def _async_logged_in(self, site: tesla_cloud.EnergySite) -> ConfigFlowResult:
        raise NotImplementedError

    async def async_step_login(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if self._login is None:
            self._login = tesla_cloud.start_login()

        if user_input is not None:
            pasted = user_input[CONF_CALLBACK]
            # A new link is only needed once a code from this one reached
            # Tesla (codes work once). A paste that fails before that, or a
            # refresh token, leaves the link as it is, so a tab still open
            # on it keeps working.
            code_sent = False
            try:
                if tesla_cloud.is_refresh_token(pasted):
                    self._token = await tesla_cloud.refresh_login(pasted)
                else:
                    try:
                        code = tesla_cloud.parse_callback(pasted, self._login.state)
                    except tesla_cloud.TeslaAuthError as err:
                        _LOGGER.debug("Not a callback from the current sign-in link: %s", err)
                        errors["base"] = "invalid_callback"
                        return self._login_form(errors)
                    code_sent = True
                    self._token = await tesla_cloud.exchange_code(code, self._login.code_verifier)
                self._email = tesla_cloud.token_email(self._token) or "tesla"
                self._sites = await tesla_cloud.energy_sites(self._token["access_token"])
            except tesla_cloud.TeslaRefused as err:
                _LOGGER.warning("Tesla sign-in worked but the Owner API refused the token: %s", scrub(err))
                errors["base"] = "owner_api_refused"
                if code_sent:
                    self._login = tesla_cloud.start_login()
            except tesla_cloud.TeslaAuthError as err:
                _LOGGER.debug("Tesla login failed: %s", err)
                if code_sent:
                    errors["base"] = "invalid_auth"
                    self._login = tesla_cloud.start_login()
                else:
                    errors["base"] = "invalid_token"
            except tesla_cloud.TeslaCloudError as err:
                _LOGGER.warning("Tesla account error: %s", scrub(err))
                errors["base"] = "cloud_error"
                if code_sent:
                    self._login = tesla_cloud.start_login()
            else:
                if not self._sites:
                    return self.async_abort(reason="no_sites")  # type: ignore[attr-defined]
                await self.hass.async_add_executor_job(
                    tesla_cloud.save_token, self._token, self._folder, self._email)
                matching = [s for s in self._sites if self._din and s.din == self._din]
                if matching:
                    return await self._async_site_chosen(matching[0])
                if len(self._sites) == 1:
                    return await self._async_site_chosen(self._sites[0])
                return await self.async_step_site()

        return self._login_form(errors)

    def _login_form(self, errors: dict[str, str]) -> ConfigFlowResult:
        assert self._login
        return self.async_show_form(  # type: ignore[attr-defined]
            step_id="login",
            data_schema=vol.Schema({vol.Required(CONF_CALLBACK): str}),
            description_placeholders={"url": self._login.url},
            errors=errors,
        )

    async def async_step_site(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            site = next(s for s in self._sites if str(s.site_id) == user_input[CONF_SITE])
            return await self._async_site_chosen(site)
        options = [SelectOptionDict(value=str(s.site_id), label=f"{s.name} ({s.din})") for s in self._sites]
        return self.async_show_form(  # type: ignore[attr-defined]
            step_id="site",
            data_schema=vol.Schema({vol.Required(CONF_SITE): SelectSelector(SelectSelectorConfig(options=options))}),
        )

    async def _async_site_chosen(self, site: tesla_cloud.EnergySite) -> ConfigFlowResult:
        if self._din and site.din and site.din != self._din:
            return self.async_abort(reason="wrong_powerwall")  # type: ignore[attr-defined]
        # Kept for entries made before 2.2; new entries pass the site id directly.
        await self.hass.async_add_executor_job(tesla_cloud.save_site, self._folder, site.site_id)
        return await self._async_logged_in(site)

    def _account_data(self, site: tesla_cloud.EnergySite) -> dict[str, Any]:
        return {CONF_OWNERS_EMAIL: self._email, CONF_OWNERS_AUTHPATH: self._folder, CONF_SITE_ID: site.site_id}


class TedapiConfigFlow(TeslaLoginMixin, config_entry_oauth2_flow.AbstractOAuth2FlowHandler, domain=DOMAIN):
    """Set up a Powerwall."""

    DOMAIN = DOMAIN
    VERSION = 1
    MINOR_VERSION = 2

    def __init__(self) -> None:
        super().__init__()
        self._init_login()
        self._mode = MODE_V1R
        self._register = False
        # A Fleet API sign-in made in this flow (Tesla Fleet or Teslemetry):
        # what goes into the entry data, and the client for registering a key.
        self._fleet: dict[str, Any] | None = None
        self._fleet_api: fleet.FleetApi | None = None
        # Reauth started only to sign in to the Fleet API.
        self._fleet_only = False
        self._cloud_wanted = False
        # A sign-in made only to register the key: kept as the cloud backup
        # (True) or forgotten, local only (False). None: not asked yet.
        self._keep_signin: bool | None = None
        self._site: tesla_cloud.EnergySite | None = None
        self._public_der: bytes | None = None
        # Reauth started because the gateway refuses the key.
        self._key_refused = False
        # Options -> Register a new signed key: a key of its own is made, and
        # this is its file until the entry is switched to it (removed again
        # if the flow ends before that).
        self._new_key = False
        # A Fleet API sign-in started on its own (options or a repair): its
        # menu can be cancelled.
        self._fleet_cancel = False
        self._made_key: str | None = None
        self._key_state: int | None = None
        self._verify_task: asyncio.Task | None = None
        self._din: str | None = None
        self._found: list[dict[str, str]] = []
        self._data: dict[str, Any] = {}
        # MAC of a gateway found by DHCP discovery, saved with the entry.
        self._dhcp_mac: str | None = None
        # False: the signed connection without the customer login (#23).
        self._customer_login = True

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> TedapiOptionsFlow:
        return TedapiOptionsFlow()

    @property
    def logger(self) -> logging.Logger:
        return _LOGGER

    # ------------------------------------------------------------------
    # Find the gateway
    # ------------------------------------------------------------------

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["gateway", "scan", "cloud_only"])

    async def async_step_cloud_only(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """No local connection (2.10.0): a Tesla sign-in and its energy site
        are the whole setup. The gateway is never asked."""
        self._mode, self._register = MODE_CLOUD, False
        return self.async_show_menu(step_id="cloud_only", menu_options=["login", "fleet_oauth", "teslemetry"])

    async def async_step_scan(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            if user_input[CONF_FOUND] != MANUAL:
                self._data[CONF_HOST] = user_input[CONF_FOUND]
            return await self.async_step_gateway()
        try:
            self._found = await _scan(self.hass)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Network scan failed: %s", err)
            self._found = []
        configured = {e.data.get(CONF_HOST) for e in self._async_current_entries()}
        found = [f for f in self._found if f.get("ip") and f["ip"] not in configured]
        if not found:
            return await self.async_step_gateway(errors={"base": "none_found"})
        options = [SelectOptionDict(value=f["ip"], label=f"{f['ip']} ({f.get('din') or 'Powerwall'})")
                   for f in found]
        options.append(SelectOptionDict(value=MANUAL, label=MANUAL))
        return self.async_show_form(
            step_id="scan",
            data_schema=vol.Schema({vol.Required(CONF_FOUND, default=found[0]["ip"]): SelectSelector(
                SelectSelectorConfig(options=options, translation_key="found"))}),
        )

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """A gateway joined the network: follow a known one to its new address,
        or offer to set up a new one.

        A gateway is recognised by its MAC, and followed to a new address only
        if it presents there the TLS certificate recorded at its old one (a MAC
        can be copied): no stored password is ever sent to a discovered
        address that can't show it's this gateway. An entry learns its
        gateway's MAC from a discovery at the address it already uses, or when
        the user sets it up or confirms it with the password. An unknown MAC is
        offered as a new gateway."""
        ip = discovery_info.ip
        mac = _mac(discovery_info.macaddress)
        await self.async_set_unique_id(mac)
        self._abort_if_unique_id_configured()
        for entry in self._async_current_entries(include_ignore=False):
            host = entry.data.get(CONF_HOST)
            if mac in (entry.data.get(CONF_MACS) or []):
                if host in (ip, DEFAULT_HOST_WIFI) or entry.data.get(CONF_CONNECTION_MODE) != MODE_V1R:
                    # Same address, or set up over the gateway's Wi-Fi
                    # hotspot (keep the hotspot address it connects to).
                    return self.async_abort(reason="already_configured")
                # The entry's title, masked (a default title holds the DIN),
                # and no addresses.
                pinned = entry.data.get(CONF_GATEWAY_CERT)
                shown = await self.hass.async_add_executor_job(gateway.cert_fingerprint, ip) if pinned else None
                if not (pinned and shown and hmac.compare_digest(str(pinned), shown)):
                    _LOGGER.warning("%s: a device with the gateway's MAC appeared at another address, but it "
                                    "couldn't show it's this gateway (%s); not followed", scrub(entry.title),
                                    "no certificate recorded yet" if not pinned else "another certificate")
                    ir.async_create_issue(
                        self.hass, DOMAIN, f"gateway_address_changed_{entry.entry_id}", is_fixable=False,
                        severity=ir.IssueSeverity.WARNING, translation_key="gateway_address_changed",
                        translation_placeholders={"name": scrub(entry.title)})
                    return self.async_abort(reason="already_configured")
                _LOGGER.info("%s: the gateway's address changed", scrub(entry.title))
                self.hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_HOST: ip})
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_abort(reason="already_configured")
        for entry in self._async_current_entries(include_ignore=False):
            if entry.data.get(CONF_HOST) == ip:
                # The address this entry already talks to: remember its MAC.
                _remember_mac(self.hass, entry, mac)
                return self.async_abort(reason="already_configured")
        self._dhcp_mac = mac
        self._data[CONF_HOST] = ip
        self.context["title_placeholders"] = {"host": ip}
        return await self.async_step_gateway()

    async def async_step_gateway(self, user_input: dict[str, Any] | None = None,
                                 errors: dict[str, str] | None = None) -> ConfigFlowResult:
        errors = dict(errors or {})
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            gw_pwd = user_input[CONF_GW_PWD].strip()
            customer_pwd = (user_input.get(CONF_CUSTOMER_PASSWORD) or "").strip()
            self._customer_login = not user_input.get(CONF_NO_CUSTOMER_LOGIN)
            if not self._customer_login:
                # Nothing to check here: the password is only used over the
                # Powerwall's own Wi-Fi, and the key isn't there yet.
                wifi_host = (user_input.get(CONF_WIFI_HOST) or "").strip()
                if await self.hass.async_add_executor_job(
                        _wifi_password_refused, wifi_host, host, gw_pwd, "", True):
                    errors = {CONF_GW_PWD: "wifi_fallback_password_refused"}
                else:
                    self._data.update({CONF_HOST: host, CONF_GW_PWD: gw_pwd, CONF_FULL_PASSWORD_LOGIN: False,
                                       CONF_CUSTOMER_PASSWORD: "",
                                       CONF_WIFI_HOST: wifi_host if wifi_host != host else ""})
                    return await self.async_step_access()
                self._data.update(user_input)
                return self._gateway_form(errors)
            try:
                self._din, full = await self.hass.async_add_executor_job(_check_gateway, host, gw_pwd,
                                                                         customer_pwd)
            except (gateway.GatewayUnreachable, gateway.GatewayPasswordRejected) as err:
                _LOGGER.debug("Gateway check at %s failed: %s", host, err)
                errors = _password_errors(err, customer_pwd)
                # A gateway that no longer takes its default password has an
                # owner who can set one: say so rather than offer Wi-Fi only.
                if (isinstance(err, gateway.GatewayPasswordRejected) and not customer_pwd
                        and not isinstance(err, gateway.GatewayDefaultPasswordRefused)):
                    try:
                        din = await self.hass.async_add_executor_job(_wifi_only_din, host, gw_pwd)
                    except (gateway.GatewayUnreachable, gateway.GatewayPasswordRejected):
                        pass
                    else:
                        if din:
                            await self.async_set_unique_id(din, raise_on_progress=False)
                            self._abort_if_known_gateway()
                            self._din = din
                        self._data.update({CONF_HOST: host, CONF_GW_PWD: gw_pwd, CONF_FULL_PASSWORD_LOGIN: False,
                                           CONF_CUSTOMER_PASSWORD: "", CONF_WIFI_HOST: ""})
                        return await self.async_step_wifi_only()
            else:
                if self._din:
                    await self.async_set_unique_id(self._din, raise_on_progress=False)
                    self._abort_if_known_gateway()
                wifi_host = (user_input.get(CONF_WIFI_HOST) or "").strip()
                if await self.hass.async_add_executor_job(_wifi_password_refused, wifi_host, host, gw_pwd,
                                                          customer_pwd):
                    errors = {CONF_GW_PWD: "wifi_fallback_password_refused"}
                else:
                    self._data.update({
                        CONF_HOST: host,
                        CONF_GW_PWD: gw_pwd,
                        CONF_FULL_PASSWORD_LOGIN: full,
                        CONF_CUSTOMER_PASSWORD: customer_pwd,
                        CONF_WIFI_HOST: wifi_host if wifi_host != host else "",
                    })
                    return await self.async_step_access()
            self._data.update(user_input)
        return self._gateway_form(errors)

    def _gateway_form(self, errors: dict[str, str]) -> ConfigFlowResult:
        host = self._data.get(CONF_HOST, "")
        schema = vol.Schema({
            vol.Required(CONF_HOST, default=host): str,
            vol.Required(CONF_GW_PWD, default=self._data.get(CONF_GW_PWD, "")): PASSWORD,
            # Suggested, not a default: a default would come back when the
            # field is cleared (the frontend leaves an empty field out).
            # Empty unless entered: only some setups have Home Assistant on
            # the Powerwall's own Wi-Fi too (an unreachable one raises a repair).
            vol.Optional(CONF_WIFI_HOST, description={"suggested_value": self._data.get(
                CONF_WIFI_HOST, "")}): str,
            vol.Optional(CONF_CUSTOMER_PASSWORD, description={"suggested_value": self._data.get(
                CONF_CUSTOMER_PASSWORD, "")}): PASSWORD,
            vol.Optional(CONF_NO_CUSTOMER_LOGIN, default=not self._customer_login): bool,
        })
        return self.async_show_form(step_id="gateway", data_schema=schema, errors=errors)

    async def async_step_access(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if not self._customer_login:
            # Signed or nothing: the Wi-Fi password connection is another choice.
            return self.async_show_menu(step_id="access", menu_options=["register", "key_upload"])
        return self.async_show_menu(step_id="access", menu_options=["register", "key_upload", "wifi"])

    async def async_step_no_login(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The customer login was refused: a signed connection without it
        (#23). The key is registered or uploaded as usual."""
        self._customer_login = False
        return await self.async_step_access()

    async def async_step_din(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Without the customer login the gateway doesn't tell its DIN, and
        the signed connection needs it. Asked for only when neither the
        Powerwall's Wi-Fi nor a Tesla sign-in gave it."""
        if user_input is not None:
            self._din = user_input[CONF_DIN].strip()
            return await self._async_connect()
        return self.async_show_form(step_id="din", data_schema=vol.Schema({vol.Required(CONF_DIN): str}))

    # ------------------------------------------------------------------
    # Access methods
    # ------------------------------------------------------------------

    async def async_step_register(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._mode, self._register = MODE_V1R, True
        return await self.async_step_signin()

    # ------------------------------------------------------------------
    # Tesla sign-in: Owner API (login), Tesla Fleet (OAuth) or Teslemetry
    # ------------------------------------------------------------------

    async def async_step_signin(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="signin", menu_options=["login", "fleet_oauth", "teslemetry"])

    async def async_step_fleet_signin(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A Fleet API sign-in only (reauth from the options, a repair, or
        Home Assistant asking after Tesla refused the refresh token)."""
        self._fleet_only = True
        menu = ["fleet_oauth", "teslemetry"]
        if self._fleet_cancel:
            menu.append("fleet_cancel")
        return self.async_show_menu(step_id="fleet_signin", menu_options=menu)

    async def async_step_fleet_cancel(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Cancel a Fleet API sign-in started from the options or a repair:
        nothing changes, and the Reauthenticate prompt goes."""
        return self.async_abort(reason="fleet_signin_cancelled")

    async def async_step_fleet_oauth(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Tesla Fleet: the user's own developer app. Without application
        credentials, the standard step stops with missing_credentials and
        Home Assistant offers to add them."""
        return await self.async_step_pick_implementation()

    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Tesla Fleet signed in: find this Powerwall's site (no entry yet)."""
        token = data["token"]
        server = fleet.fleet_server(str(token.get("access_token") or ""))
        api = fleet.FleetApi(async_get_clientsession(self.hass), fleet.static_token(token["access_token"]),
                             server, PROVIDER_TESLA_FLEET)
        self._fleet = {CONF_FLEET_PROVIDER: PROVIDER_TESLA_FLEET, CONF_FLEET_SERVER: server,
                       "auth_implementation": data["auth_implementation"], "token": token}
        try:
            return await self._async_fleet_sites(api)
        except fleet.FleetNotRegistered as err:
            _LOGGER.warning("Tesla Fleet: the developer app isn't registered in this region: %s", scrub(err))
            return self.async_abort(reason="fleet_not_registered", description_placeholders=LINKS)
        except fleet.FleetAuthError as err:
            _LOGGER.warning("Tesla Fleet refused the new sign-in: %s", scrub(err))
            return self.async_abort(reason="fleet_refused")
        except (fleet.FleetError, fleet.FleetTimeout) as err:
            _LOGGER.warning("Tesla Fleet error: %s", scrub(err))
            return self.async_abort(reason="fleet_error")

    async def async_step_teslemetry(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_ACCESS_TOKEN].strip()
            api = fleet.FleetApi(async_get_clientsession(self.hass), fleet.static_token(token),
                                 fleet.TESLEMETRY_SERVER, PROVIDER_TESLEMETRY)
            self._fleet = {CONF_FLEET_PROVIDER: PROVIDER_TESLEMETRY, CONF_FLEET_SERVER: fleet.TESLEMETRY_SERVER,
                           CONF_FLEET_TOKEN: token}
            try:
                await api.use_teslemetry_region()  # saved with the sign-in
                return await self._async_fleet_sites(api)
            except fleet.FleetAuthError as err:
                _LOGGER.debug("Teslemetry refused the token: %s", err)
                errors["base"] = "invalid_token"
            except (fleet.FleetError, fleet.FleetTimeout) as err:
                _LOGGER.warning("Teslemetry error: %s", scrub(err))
                errors["base"] = "cloud_error"
            self._fleet = None
        return self.async_show_form(
            step_id="teslemetry",
            data_schema=vol.Schema({vol.Required(CONF_ACCESS_TOKEN): PASSWORD}),
            description_placeholders=LINKS,
            errors=errors,
        )

    async def _async_fleet_sites(self, api: fleet.FleetApi) -> ConfigFlowResult:
        """This Powerwall's energy site in the Fleet API account: matched by
        its DIN, the only one, or chosen."""
        self._sites = await api.energy_sites()
        self._fleet_api = api
        if self._fleet is not None:
            self._fleet[CONF_FLEET_SERVER] = api.server  # the region that answered
        if not self._sites:
            return self.async_abort(reason="no_sites")
        matching = [s for s in self._sites if self._din and s.din == self._din]
        if matching:
            return await self._async_site_chosen(matching[0])
        if len(self._sites) == 1:
            return await self._async_site_chosen(self._sites[0])
        return await self.async_step_site()

    async def _async_site_chosen(self, site: tesla_cloud.EnergySite) -> ConfigFlowResult:
        if self._fleet is None:
            return await super()._async_site_chosen(site)
        if self._din and site.din and site.din != self._din:
            return self.async_abort(reason="wrong_powerwall")
        self._fleet[CONF_FLEET_SITE_ID] = site.site_id
        self._site = site
        if self._fleet_only:
            entry = self._get_reauth_entry()
            data = {k: v for k, v in entry.data.items() if k not in FLEET_DATA_KEYS}
            return self._update_and_reload(entry, data={**data, **self._fleet}, options=_options_with_fleet(entry))
        if self._register:
            return await self.async_step_register_key()
        return await self._async_finish()

    async def async_step_key_upload(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._mode, self._register = MODE_V1R, False
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                self._data[CONF_RSA_KEY_PATH] = await self.hass.async_add_executor_job(
                    _store_key, self.hass, user_input[CONF_KEY_FILE], self._folder)
            except InvalidRsaKey:
                errors[CONF_KEY_FILE] = "invalid_rsa_key"
            else:
                self._cloud_wanted = bool(user_input.get(CONF_CLOUD))
                return await self._async_connect()
        fields: dict[Any, Any] = {vol.Required(CONF_KEY_FILE): KEY_FILE}
        if self.source != SOURCE_REAUTH:
            fields[vol.Optional(CONF_CLOUD, default=False)] = bool
        return self.async_show_form(step_id="key_upload", data_schema=vol.Schema(fields), errors=errors)

    async def async_step_wifi_only(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The customer login was refused, but the Powerwall's own Wi-Fi took
        the gateway password: only the Wi-Fi password connection can work
        without the customer password (#23). Or go back and enter it."""
        return self.async_show_menu(step_id="wifi_only", menu_options=["wifi", "no_login", "gateway"])

    async def async_step_wifi(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._mode, self._register = MODE_WIFI, False
        self._customer_login = True  # not a signed connection: nothing to leave out
        if user_input is not None:
            self._data[CONF_HOST] = user_input[CONF_HOST].strip()
            self._cloud_wanted = bool(user_input.get(CONF_CLOUD))
            return await self._async_connect()
        host = self._data.get(CONF_HOST, DEFAULT_HOST_WIFI)
        return self.async_show_form(
            step_id="wifi",
            data_schema=vol.Schema({
                vol.Required(CONF_HOST, default=host if host == DEFAULT_HOST_WIFI else DEFAULT_HOST_WIFI): str,
                vol.Optional(CONF_CLOUD, default=False): bool,
            }),
        )

    # ------------------------------------------------------------------
    # Tesla account -> key registration
    # ------------------------------------------------------------------

    async def _async_logged_in(self, site: tesla_cloud.EnergySite) -> ConfigFlowResult:
        self._site = site
        if self._register:
            return await self.async_step_register_key()
        return await self._async_finish()

    async def _async_register(self) -> int | None:
        """Register the key (again) through the Fleet API or the Owner API."""
        assert self._public_der
        if self._fleet_api is not None and self._fleet:
            return await fleet.async_register_key(self._fleet_api, self._fleet[CONF_FLEET_SITE_ID], self._public_der)
        assert self._site and self._token
        return await tesla_cloud.register_key(self._site.site_id, self._token["access_token"], self._public_der)

    async def _async_key_state(self) -> int | None:
        assert self._public_der
        if self._fleet_api is not None and self._fleet:
            return await fleet.async_key_state(self._fleet_api, self._fleet[CONF_FLEET_SITE_ID], self._public_der)
        assert self._site and self._token
        return await tesla_cloud.key_state(self._site.site_id, self._token["access_token"], self._public_der)

    async def async_step_register_key(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        try:
            # A new key is made once per flow (registering again after a
            # missed confirmation keeps it). Otherwise: the entry's own key
            # (reauth), or the folder's first key.
            make = self._new_key and self._made_key is None
            key_path, self._public_der = await self.hass.async_add_executor_job(partial(
                tesla_cloud.ensure_rsa_key, self._folder,
                self._made_key or self._data.get(CONF_RSA_KEY_PATH), new=make))
            if make:
                self._made_key = key_path
            self._key_state = await self._async_register()
        except _REGISTER_ERRORS as err:
            _LOGGER.warning("Key registration failed: %s", scrub(err))
            return self.async_abort(reason=_register_failure(err), description_placeholders=LINKS)
        self._data[CONF_RSA_KEY_PATH] = key_path
        if self._key_state == tesla_cloud.KEY_VERIFIED:
            return await self._async_connect()
        return await self.async_step_verify()

    async def _async_wait_verified(self) -> int | None:
        """Check the key every VERIFY_POLL_SECONDS until the Powerwall confirms
        it; re-register once if the 10-minute window closes."""
        reregistered = False
        state = self._key_state
        deadline = self.hass.loop.time() + 2 * VERIFY_WINDOW_SECONDS
        while self.hass.loop.time() < deadline:
            await asyncio.sleep(VERIFY_POLL_SECONDS)
            try:
                state = await self._async_key_state()
                if state == tesla_cloud.KEY_TIMEOUT and not reregistered:
                    reregistered = True
                    state = await self._async_register()
            except _REGISTER_ERRORS as err:
                _LOGGER.debug("Key state check failed: %s", err)
                continue
            if state in (tesla_cloud.KEY_VERIFIED, tesla_cloud.KEY_REMOVED) \
                    or (state == tesla_cloud.KEY_TIMEOUT and reregistered):
                return state
        return state

    async def async_step_verify(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._public_der
        if self._verify_task is None:
            self._verify_task = self.hass.async_create_task(self._async_wait_verified())
        if not self._verify_task.done():
            return self.async_show_progress(
                step_id="verify",
                progress_action="confirm_key",
                progress_task=self._verify_task,
                description_placeholders={"fingerprint": tesla_cloud.fingerprint(self._public_der)[:16]},
            )
        try:
            self._key_state = self._verify_task.result()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Key confirmation failed: %s", scrub(err))
            self._key_state = None
        self._verify_task = None
        if self._key_state == tesla_cloud.KEY_VERIFIED:
            return self.async_show_progress_done(next_step_id="verified")
        return self.async_show_progress_done(next_step_id="verify_failed")

    async def async_step_verified(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._async_connect()

    async def async_step_verify_failed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            # Registering the same key again opens a new confirmation window.
            return await self.async_step_register_key()
        return self.async_show_form(step_id="verify_failed", data_schema=vol.Schema({}))

    # ------------------------------------------------------------------
    # Connect and finish
    # ------------------------------------------------------------------

    async def _async_connect(self) -> ConfigFlowResult:
        data = self._data
        no_login = self._mode == MODE_V1R and not self._customer_login
        if no_login and not self._din:
            # The gateway's DIN: from the Tesla sign-in's site, or asked for.
            if self._site and self._site.din:
                self._din = self._site.din
            else:
                return await self.async_step_din()
        try:
            din = await self.hass.async_add_executor_job(partial(
                _probe, self.hass, self._mode, data[CONF_HOST], data.get(CONF_GW_PWD, ""),
                data.get(CONF_RSA_KEY_PATH, ""),
                full_login=bool(data.get(CONF_FULL_PASSWORD_LOGIN)),
                customer_pwd=data.get(CONF_CUSTOMER_PASSWORD, ""),
                customer_login=not no_login, din=self._din or ""))
        except (CannotConnect, KeyNotAccepted, InvalidRsaKey, PasswordRequired, LoginRequired) as err:
            _LOGGER.debug("Connection check failed: %r", err)
            if self.source == SOURCE_REAUTH:
                # The entry exists: going back to the gateway step would end
                # in "already configured" (and drop a key just confirmed).
                return self._show_reauth_connect_failed(_gateway_errors(err))
            return self.async_show_form(
                step_id="connect_failed", data_schema=vol.Schema({}),
                errors=_gateway_errors(err))
        if self._site and self._site.din and self._site.din != din:
            return self.async_abort(reason="wrong_powerwall")
        if self.source == SOURCE_REAUTH:
            await self.async_set_unique_id(din)
            self._abort_if_unique_id_mismatch(reason="wrong_powerwall")
        else:
            await self.async_set_unique_id(din, raise_on_progress=False)
            self._abort_if_known_gateway()
        self._din = din
        if self._token is None and self._fleet is None and self._cloud_wanted:
            return await self.async_step_signin()
        if self._register and self._keep_signin is None and (
                self.source != SOURCE_REAUTH or not fleet.has_signin(self._get_reauth_entry().data)):
            # In a reauth too, for an entry without a sign-in (local only):
            # the one made to register its new key isn't kept unless asked.
            return await self.async_step_keep_signin()
        return await self._async_finish()

    async def async_step_keep_signin(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The key works. The sign-in was made to register it: keep it as the
        cloud backup, or forget it and stay local only."""
        return self.async_show_menu(step_id="keep_signin", menu_options=["keep_cloud", "local_only"])

    async def async_step_keep_cloud(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._keep_signin = True
        return await self._async_finish()

    async def async_step_local_only(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Local only: the sign-in isn't kept, and its saved tokens are removed
        (unless another entry uses the same Tesla account)."""
        self._keep_signin = False
        if self._token is not None:
            entry_id = self._get_reauth_entry().entry_id if self.source == SOURCE_REAUTH else None
            await _async_forget_signin(self.hass, entry_id, self._email, self._folder)
        self._token = None
        self._fleet = self._fleet_api = None
        return await self._async_finish()

    async def async_step_connect_failed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Shown when the final connection check fails; submitting goes back to
        the gateway step (address, password) to correct it."""
        return await self.async_step_gateway()

    def _show_reauth_connect_failed(self, errors: dict[str, str]) -> ConfigFlowResult:
        return self.async_show_form(
            step_id="reauth_connect_failed",
            data_schema=vol.Schema({vol.Required(CONF_NEXT, default=RETRY): SelectSelector(SelectSelectorConfig(
                options=[RETRY, START_OVER], translation_key="reauth_connect_failed", mode=SelectSelectorMode.LIST))}),
            errors=errors)

    async def async_step_reauth_connect_failed(self, user_input: dict[str, Any] | None = None
                                               ) -> ConfigFlowResult:
        """The final check failed in a reauth: try again with the same key and
        passwords (the gateway was briefly away, or still applying the key),
        or go back to the menu the reauth started from."""
        if user_input is None:
            return self._show_reauth_connect_failed({})
        if user_input[CONF_NEXT] == RETRY:
            return await self._async_connect()
        if self._new_key:
            return await self.async_step_new_key()
        if self._key_refused:
            return await self.async_step_reauth_key()
        return await self.async_step_reauth_confirm()

    async def _async_finish_cloud(self) -> ConfigFlowResult:
        """Cloud only: the entry is the energy site's gateway, under the id
        Tesla's cloud gives for it. A local connection reports the same id, so
        adding one later (Reconfigure) keeps the entry and its entities."""
        assert self._site
        if not self._site.din:
            return self.async_abort(reason="cloud_no_gateway_id")
        await self.async_set_unique_id(self._site.din, raise_on_progress=False)
        self._abort_if_unique_id_configured()
        data: dict[str, Any] = {CONF_CONNECTION_MODE: MODE_CLOUD, CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL}
        if self._token is not None:
            data.update(self._account_data(self._site))
        if self._fleet is not None:
            data.update(self._fleet)
        options = {CONF_CLOUD_BACKENDS: BACKEND_FLEET} if self._fleet is not None else {}
        return self.async_create_entry(title=f"Powerwall {self.unique_id} (cloud)", data=data, options=options)

    async def _async_finish(self) -> ConfigFlowResult:
        if self._mode == MODE_CLOUD and self.source != SOURCE_REAUTH:
            return await self._async_finish_cloud()
        if not self.unique_id or not self._din:
            return await self._async_connect()
        data = dict(self._data)
        data.pop(CONF_NO_CUSTOMER_LOGIN, None)  # the form's tick box
        data[CONF_CONNECTION_MODE] = self._mode
        if self._mode == MODE_V1R and not self._customer_login:
            data[CONF_CUSTOMER_LOGIN] = False
        if self._dhcp_mac:
            data[CONF_MACS] = [self._dhcp_mac]
        if self._mode != MODE_V1R:
            data.pop(CONF_WIFI_HOST, None)
            data.pop(CONF_RSA_KEY_PATH, None)
        if self._token is not None and self._site:
            data.update(self._account_data(self._site))
        if self._fleet is not None:
            data.update(self._fleet)
        if self.source == SOURCE_REAUTH:
            entry = self._get_reauth_entry()
            self._retire_key(entry, data.get(CONF_RSA_KEY_PATH))
            if self._fleet is not None:
                return self._update_and_reload(
                    entry, data={**{k: v for k, v in entry.data.items() if k not in FLEET_DATA_KEYS}, **data},
                    options=_options_with_fleet(entry))
            if self._keep_signin and self._token is not None:
                # An entry without a sign-in kept the one made to register
                # its new key: it's the cloud backup from now on.
                return self._update_and_reload(entry, data={**entry.data, **data},
                                               options=_options_with_owner(entry))
            return self._update_and_reload(entry, data={**entry.data, **data})
        data.setdefault(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        label = "v1r" if self._mode == MODE_V1R else "Wi-Fi"
        # A Fleet API sign-in made in setup is the cloud backup.
        options = {CONF_CLOUD_BACKENDS: BACKEND_FLEET} if self._fleet is not None else {}
        return self.async_create_entry(title=f"Powerwall {self.unique_id} ({label})", data=data,
                                       options=options)

    # ------------------------------------------------------------------
    # Reauth: the gateway refuses the password or the key
    # ------------------------------------------------------------------

    def _update_and_reload(self, entry: ConfigEntry, *, data: Mapping[str, Any],
                           options: Mapping[str, Any] | None = None) -> ConfigFlowResult:
        """Save the entry and finish, then reload it once. The update listener
        reloads it for most changes (Home Assistant wants that, not a reload
        from the flow, for entries with a listener); for the rest (a token
        only, live options, nothing changed, or not loaded) it's scheduled
        here."""
        from . import reloads_on_update  # noqa: PLC0415

        new_options = dict(entry.options if options is None else options)
        listener_reloads = reloads_on_update(entry, data, new_options)
        result = self.async_update_and_abort(entry, data=data, options=new_options)
        if not listener_reloads:
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return result

    def _retire_key(self, entry: ConfigEntry, new_path: str | None) -> None:
        """The entry is switching to another key, which the Powerwall has just
        accepted: remove the key it used, unless another entry uses that file
        (keys outside the integration folder are never removed). The
        Powerwall itself keeps trusting the old key."""
        made, self._made_key = self._made_key, None  # in use now: not removed with the flow
        if made and new_path and os.path.abspath(made) != os.path.abspath(new_path):
            # Made here, then another key was used instead (Start over).
            self.hass.async_add_executor_job(tesla_cloud.remove_key_files, self._folder, made)
        old_path = entry.data.get(CONF_RSA_KEY_PATH)
        if not old_path or not new_path or os.path.abspath(old_path) == os.path.abspath(new_path):
            return
        old_file = os.path.abspath(old_path)
        if any(other.entry_id != entry.entry_id and other.data.get(CONF_RSA_KEY_PATH)
               and os.path.abspath(other.data[CONF_RSA_KEY_PATH]) == old_file
               for other in self._async_current_entries(include_ignore=False)):
            return
        _LOGGER.info("Powerwall %s uses a new key; removing the previous key file", entry.unique_id)
        self.hass.async_add_executor_job(tesla_cloud.remove_key_files, self._folder, old_path)

    @callback
    def async_remove(self) -> None:
        """The flow ended: a new key made here that no entry switched to
        (cancelled, or the Powerwall never confirmed it) is removed."""
        if self._verify_task is not None and not self._verify_task.done():
            self._verify_task.cancel()
        if self._made_key:
            self.hass.async_add_executor_job(tesla_cloud.remove_key_files, self._folder, self._made_key)
            self._made_key = None

    def _abort_if_known_gateway(self) -> None:
        """Abort when this gateway (by its DIN) is already set up. A gateway
        found by DHCP discovery and confirmed with its password here gives
        that entry its MAC, so it can be followed to a new address."""
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, self.unique_id or "")
        if entry is not None and self._dhcp_mac:
            _remember_mac(self.hass, entry, self._dhcp_mac)
        self._abort_if_unique_id_configured()

    def _title_host(self, entry: ConfigEntry) -> None:
        """The card title ("Powerwall ({host})") needs the gateway address;
        Home Assistant only fills in the entry's name for these flows."""
        self.context["title_placeholders"] = {
            **(self.context.get("title_placeholders") or {}), "host": entry.data.get(CONF_HOST) or ""}

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        self._title_host(entry)
        self._data = {k: entry.data[k] for k in (CONF_HOST, CONF_GW_PWD, CONF_FULL_PASSWORD_LOGIN,
                                                   CONF_CUSTOMER_PASSWORD, CONF_WIFI_HOST, CONF_RSA_KEY_PATH)
                      if k in entry.data}
        self._din = entry.unique_id
        self._mode = entry.data.get(CONF_CONNECTION_MODE, MODE_V1R)
        self._customer_login = bool(entry.data.get(CONF_CUSTOMER_LOGIN, True))
        if entry_data.get(FLEET_SIGNIN):
            self._fleet_only = self._fleet_cancel = True
            return await self.async_step_fleet_signin()
        if self._mode == MODE_CLOUD:
            # Cloud only: no password or key to ask for again. Home Assistant
            # asks when Tesla refuses the Fleet API refresh token.
            return await self.async_step_fleet_signin()
        if entry_data.get(NEW_KEY):
            self._new_key = True
            return await self.async_step_new_key()
        if entry_data.get(REAUTH_KEY_REFUSED):
            self._key_refused = True
            return await self.async_step_reauth_key()
        return await self.async_step_reauth_confirm()

    async def async_step_new_key(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Started from the options: register another key while the current
        one still works. The new key is made or uploaded into a file of its
        own; the entry (and its key file) only change once the Powerwall has
        confirmed the new key and the connection check passes with it."""
        return self.async_show_menu(step_id="new_key", menu_options=["register", "key_upload", "keep_key"])

    async def async_step_keep_key(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Cancel a new key asked for in the options: the current key stays,
        and the Reauthenticate prompt goes."""
        return self.async_abort(reason="new_key_cancelled")

    async def async_step_reauth_key(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The gateway refuses the key, while the password works: the key was
        removed in the Tesla app, or dropped by a firmware update. A new key
        first; for an entry without a sign-in, the one made to register it
        can be removed again afterwards (keep_signin)."""
        menu = ["register", "key_upload", "reauth_password"]
        if fleet.signed_in(self._get_reauth_entry().data):
            menu.append("fleet_signin")
        return self.async_show_menu(step_id="reauth_key", menu_options=menu)

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        menu = ["reauth_password", "register", "key_upload"]
        if fleet.signed_in(self._get_reauth_entry().data):
            # Home Assistant also asks here when Tesla refuses the Fleet API
            # refresh token.
            menu.append("fleet_signin")
        return self.async_show_menu(step_id="reauth_confirm", menu_options=menu)

    async def async_step_reauth_password(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            gw_pwd = user_input[CONF_GW_PWD].strip()
            customer_pwd = (user_input.get(CONF_CUSTOMER_PASSWORD) or "").strip()
            try:
                _, full = await self.hass.async_add_executor_job(_check_gateway, self._data[CONF_HOST], gw_pwd,
                                                                 customer_pwd)
            except (gateway.GatewayUnreachable, gateway.GatewayPasswordRejected) as err:
                errors = _password_errors(err, customer_pwd)
            else:
                entry = self._get_reauth_entry()
                if await self.hass.async_add_executor_job(
                        _wifi_password_refused, entry.data.get(CONF_WIFI_HOST) or "", self._data[CONF_HOST],
                        gw_pwd, customer_pwd):
                    errors = {CONF_GW_PWD: "wifi_fallback_password_refused"}
                else:
                    # A password the gateway takes: the customer login is used
                    # from now on, also by an entry that did without it.
                    data = {k: v for k, v in entry.data.items() if k != CONF_CUSTOMER_LOGIN}
                    return self._update_and_reload(
                        entry, data={**data, CONF_GW_PWD: gw_pwd, CONF_FULL_PASSWORD_LOGIN: full,
                                     CONF_CUSTOMER_PASSWORD: customer_pwd})
        return self.async_show_form(
            step_id="reauth_password",
            data_schema=vol.Schema({
                vol.Required(CONF_GW_PWD): PASSWORD,
                # Suggested, so re-entering only the sticker password keeps a
                # customer password set earlier; clearing the field removes it.
                vol.Optional(CONF_CUSTOMER_PASSWORD, description={"suggested_value": (
                    self._get_reauth_entry().data.get(CONF_CUSTOMER_PASSWORD) or "")}): PASSWORD,
            }),
            errors=errors,
        )

    # ------------------------------------------------------------------
    # Reconfigure: change addresses, password or key; Wi-Fi entries can
    # switch to v1r by giving a key path.
    # ------------------------------------------------------------------

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        self._title_host(entry)
        errors: dict[str, str] = {}
        current = dict(entry.data)
        # Cloud only is offered to an entry that has a cloud backup to run on.
        # A cloud-only entry gets the plain form: submitting it adds the
        # local connection.
        can_cloud = entry.data.get(CONF_CONNECTION_MODE) != MODE_CLOUD and _cloud_usable(entry)

        if user_input is not None and can_cloud and user_input.get(CONF_CLOUD_ONLY):
            runtime = getattr(entry, "runtime_data", None)
            off_grid = getattr(runtime, "off_grid", None)
            if off_grid is not None and off_grid.state is not None:
                # Only the local connection can reconnect the house.
                errors = {"base": "cloud_only_off_grid"}
            else:
                _LOGGER.info("%s: cloud only from now on; the local connection is no longer used",
                             scrub(entry.title))
                return self._update_and_reload(entry, data={**entry.data, CONF_CONNECTION_MODE: MODE_CLOUD})
            current.update(user_input)
        elif user_input is not None:
            key_path = user_input.get(CONF_RSA_KEY_PATH, "").strip()
            mode = MODE_V1R if key_path else MODE_WIFI
            host = user_input[CONF_HOST].strip()
            gw_pwd = user_input.get(CONF_GW_PWD, "").strip()
            customer_pwd = (user_input.get(CONF_CUSTOMER_PASSWORD) or "").strip()
            # Signed, without the customer login (#23): no password is tried.
            no_login = mode == MODE_V1R and bool(user_input.get(CONF_NO_CUSTOMER_LOGIN))
            if no_login:
                customer_pwd = ""
            full = False if customer_pwd or no_login else await self.hass.async_add_executor_job(
                _login_mode, host, gw_pwd)
            try:
                din = await self.hass.async_add_executor_job(partial(
                    _probe, self.hass, mode, host, gw_pwd, key_path, full_login=full,
                    customer_pwd=customer_pwd, customer_login=not no_login, din=entry.unique_id or ""))
            except (CannotConnect, KeyNotAccepted, InvalidRsaKey, PasswordRequired, LoginRequired) as err:
                errors = _gateway_errors(err)
                if isinstance(err, InvalidRsaKey):
                    errors = {CONF_RSA_KEY_PATH: "invalid_rsa_key"}
                elif mode == MODE_V1R and not no_login and isinstance(err, (CannotConnect, KeyNotAccepted)):
                    # The signed check logs in first: a refused password
                    # looks like a key that isn't accepted. Say which.
                    refused = await self.hass.async_add_executor_job(
                        _login_refused, host, gw_pwd, customer_pwd)
                    if refused:
                        errors = refused
            else:
                await self.async_set_unique_id(din)
                self._abort_if_unique_id_mismatch()
                wifi_host = user_input.get(CONF_WIFI_HOST, "").strip()
                if mode == MODE_V1R and await self.hass.async_add_executor_job(
                        _wifi_password_refused, wifi_host, host, gw_pwd, customer_pwd, no_login):
                    errors = {CONF_GW_PWD: "wifi_fallback_password_refused"}
                else:
                    data = {k: v for k, v in entry.data.items() if k != CONF_CUSTOMER_LOGIN}
                    if no_login:
                        data[CONF_CUSTOMER_LOGIN] = False
                    if host != entry.data.get(CONF_HOST):
                        # A new address: forget the MACs learnt so far (a replaced
                        # gateway, or a device that once held the old address,
                        # must not be able to pull the entry to itself). The MAC
                        # is learnt again at the new address.
                        data.pop(CONF_MACS, None)
                    return self._update_and_reload(
                        entry,
                        data={
                            **data,
                            CONF_CONNECTION_MODE: mode,
                            CONF_HOST: host,
                            CONF_GW_PWD: gw_pwd,
                            CONF_FULL_PASSWORD_LOGIN: full,
                            CONF_CUSTOMER_PASSWORD: customer_pwd,
                            CONF_RSA_KEY_PATH: key_path,
                            CONF_WIFI_HOST: wifi_host if mode == MODE_V1R and wifi_host != host else "",
                        },
                    )
            current.update(user_input)

        schema = vol.Schema({
            vol.Required(CONF_HOST, default=current.get(CONF_HOST, DEFAULT_HOST_WIFI)): str,
            vol.Required(CONF_GW_PWD, default=current.get(CONF_GW_PWD, "") or ""): PASSWORD,
            # Suggested, not defaults: clearing either field must stick.
            vol.Optional(CONF_RSA_KEY_PATH,
                         description={"suggested_value": current.get(CONF_RSA_KEY_PATH, "") or ""}): str,
            vol.Optional(CONF_WIFI_HOST,
                         description={"suggested_value": current.get(CONF_WIFI_HOST, "") or ""}): str,
            vol.Optional(CONF_CUSTOMER_PASSWORD,
                         description={"suggested_value": current.get(CONF_CUSTOMER_PASSWORD, "") or ""}): PASSWORD,
            vol.Optional(CONF_NO_CUSTOMER_LOGIN, default=bool(current.get(
                CONF_NO_CUSTOMER_LOGIN, not current.get(CONF_CUSTOMER_LOGIN, True)))): bool,
            **({vol.Optional(CONF_CLOUD_ONLY, default=False): bool} if can_cloud else {}),
        })
        return self.async_show_form(step_id="reconfigure", data_schema=schema, errors=errors)


class TedapiOptionsFlow(TeslaLoginMixin, OptionsFlow):
    """Settings, and linking or unlinking a Tesla account after setup."""

    def __init__(self) -> None:
        self._init_login()
        self._din: str | None = None

    def _backups_in_use(self) -> list[str]:
        """Cloud backups this entry uses, in order: what Unlink offers."""
        names = CLOUD_CHOICES.get(cloud_choice(self.config_entry.data, self.config_entry.options), ())
        return [name for name in names
                if name != BACKEND_OWNER or self.config_entry.data.get(CONF_OWNERS_EMAIL)]

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        menu = ["settings", "mqtt", "cloud_backup"]
        if not self.config_entry.data.get(CONF_OWNERS_EMAIL):
            menu.append("link_account")
        menu.append("fleet_signin")
        cloud_only = self.config_entry.data.get(CONF_CONNECTION_MODE) == MODE_CLOUD
        # Cloud only runs on its cloud backup: the last one can't be unlinked.
        if len(self._backups_in_use()) > (1 if cloud_only else 0):
            menu.append("unlink_account")
        signed = self.config_entry.data.get(CONF_CONNECTION_MODE, MODE_V1R) == MODE_V1R
        if signed and fleet.has_signin(self.config_entry.data):
            # Over the Wi-Fi password connection, the cloud is the only way
            # to change settings: Unlink is there for that.
            menu.append("local_only")
        if signed:
            menu.append("new_key")
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_local_only(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Local only: every Tesla sign-in kept here is removed (the Owner API
        account's saved tokens too) and the cloud backup is turned off. The
        signed key keeps working; the cloud-only entities go."""
        if user_input is not None:
            await self._async_forget_owner_account()
            data = {k: v for k, v in self.config_entry.data.items()
                    if k not in (*FLEET_DATA_KEYS, CONF_OWNERS_EMAIL, CONF_OWNERS_AUTHPATH, CONF_SITE_ID)}
            _LOGGER.info("Local only: the Tesla sign-ins kept for this Powerwall were removed")
            return self._save(data=data, options={**self.config_entry.options, CONF_CLOUD_BACKENDS: CLOUD_NONE})
        return self.async_show_form(step_id="local_only", data_schema=vol.Schema({}))

    async def async_step_new_key(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Register another signed key (e.g. through Tesla Fleet). It goes on as
        a reauthentication, which Home Assistant shows on the integration.
        Asks first, so a click by mistake starts nothing."""
        if user_input is None:
            return self.async_show_form(step_id="new_key", data_schema=vol.Schema({}))
        self.config_entry.async_start_reauth(self.hass, data={**self.config_entry.data, NEW_KEY: True})
        return self.async_abort(reason="new_key_started")

    async def async_step_fleet_signin(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Sign in to Tesla Fleet or Teslemetry (again). It goes on as a
        reauthentication: Tesla Fleet's OAuth can only finish there. Asks
        first, so a click by mistake starts nothing."""
        if user_input is None:
            return self.async_show_form(step_id="fleet_signin", data_schema=vol.Schema({}))
        self.config_entry.async_start_reauth(self.hass, data={**self.config_entry.data, FLEET_SIGNIN: True})
        return self.async_abort(reason="fleet_signin_started")

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The settings, in sections (general, alerts, dispatch, advanced).
        Saved flat in the options, as before."""
        if user_input is not None:
            flat = {key: value for name in SETTINGS_SECTIONS
                    for key, value in (user_input.get(name) or {}).items()}
            if CONF_POWER_INTERVAL in flat:
                # 0 is off; anything shorter than the minimum is the minimum.
                # Done here, not in the schema: the frontend can't show a
                # schema with a plain function in it.
                value = int(flat[CONF_POWER_INTERVAL] or 0)
                flat[CONF_POWER_INTERVAL] = 0 if value <= 0 else max(MIN_POWER_INTERVAL, value)
            return self.async_create_entry(data={**self.config_entry.options, **flat})
        opts = self.config_entry.options
        scan = opts.get(CONF_SCAN_INTERVAL, self.config_entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))

        def box(lo: int, hi: int, step: int, unit: str) -> NumberSelector:
            return NumberSelector(NumberSelectorConfig(
                min=lo, max=hi, step=step, unit_of_measurement=unit, mode=NumberSelectorMode.BOX))

        # Tesla tariff and cloud readings (cloud only): offered once a cloud
        # backup is set up. Without one, the section says how to set it up.
        cloud = cloud_choice(self.config_entry.data, opts) != CLOUD_NONE
        advanced: dict[Any, Any] = {
            **({vol.Required(CONF_TESLA_TARIFF, default=opts.get(CONF_TESLA_TARIFF, False)): bool,
                vol.Required(CONF_CLOUD_READINGS, default=opts.get(CONF_CLOUD_READINGS, False)): bool}
               if cloud else {}),
            vol.Required(CONF_DIAGNOSTICS_GATEWAY, default=opts.get(CONF_DIAGNOSTICS_GATEWAY, False)): bool,
        }
        return self.async_show_form(
            step_id="settings",
            data_schema=vol.Schema({
                vol.Required("general"): section(vol.Schema({
                    vol.Required(CONF_SCAN_INTERVAL, default=scan): vol.All(
                        box(MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL, 1, "s"), vol.Coerce(int)),
                    vol.Required(CONF_POWER_INTERVAL, default=opts.get(CONF_POWER_INTERVAL, 0)): vol.All(
                        box(0, MAX_POWER_INTERVAL, 1, "s"), vol.Coerce(int)),
                    vol.Required(CONF_RESTORE_EXPORT, default=opts.get(CONF_RESTORE_EXPORT, True)): bool,
                    vol.Required(CONF_UNIT_DEVICES, default=opts.get(CONF_UNIT_DEVICES, False)): bool,
                }), {"collapsed": False}),
                vol.Required("alerts"): section(vol.Schema({
                    vol.Required(CONF_STATUS_EVENTS, default=opts.get(CONF_STATUS_EVENTS, False)): bool,
                    vol.Required(CONF_PROBLEM_MINUTES, default=opts.get(
                        CONF_PROBLEM_MINUTES, DEFAULT_PROBLEM_MINUTES)): vol.All(
                            box(1, 240, 1, "min"), vol.Coerce(int)),
                }), {"collapsed": False}),
                vol.Required("dispatch"): section(vol.Schema({
                    vol.Required(CONF_DISPATCH_FLOOR_RESERVE, default=opts.get(
                        CONF_DISPATCH_FLOOR_RESERVE, True)): bool,
                    vol.Required(CONF_DISPATCH_MAX_WATTS, default=opts.get(
                        CONF_DISPATCH_MAX_WATTS, DISPATCH_DEFAULT_WATTS)): vol.All(
                            box(100, DISPATCH_MAX_WATTS, 100, "W"), vol.Coerce(int)),
                    vol.Required(CONF_DISPATCH_STALE_MINUTES, default=opts.get(
                        CONF_DISPATCH_STALE_MINUTES, DISPATCH_STALE_SECONDS // 60)): vol.All(
                            box(DISPATCH_STALE_MINUTES_MIN, DISPATCH_STALE_MINUTES_MAX, 1, "min"), vol.Coerce(int)),
                    vol.Required(CONF_DISPATCH_GRID_CHARGING, default=opts.get(
                        CONF_DISPATCH_GRID_CHARGING, False)): bool,
                }), {"collapsed": False}),
                vol.Required("advanced" if cloud else "advanced_no_cloud"): section(
                    vol.Schema(advanced), {"collapsed": True}),
            }),
        )

    def _other_base_topics(self) -> set[str]:
        """Base topics other entries publish under."""
        return {entry.options.get(CONF_MQTT_BASE_TOPIC) or DEFAULT_MQTT_BASE_TOPIC
                for entry in self.hass.config_entries.async_entries(DOMAIN)
                if entry.entry_id != self.config_entry.entry_id and entry.options.get(CONF_MQTT_PUBLISH)}

    async def async_step_mqtt(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """MQTT publishing (optional, off by default): through Home Assistant's
        MQTT integration, under a base topic of its own per entry. Turning it
        off, or moving it, clears the retained messages it left."""
        opts = self.config_entry.options
        errors: dict[str, str] = {}
        others = self._other_base_topics()
        if user_input is not None:
            publish = bool(user_input[CONF_MQTT_PUBLISH])
            base = str(user_input.get(CONF_MQTT_BASE_TOPIC) or "").strip()
            commands = bool(user_input.get(CONF_MQTT_COMMANDS))
            battery = commands and bool(user_input.get(CONF_MQTT_BATTERY_COMMANDS))
            secret = str(user_input.get(CONF_MQTT_SECRET) or "").strip()
            if not valid_base_topic(base):
                errors[CONF_MQTT_BASE_TOPIC] = "invalid_base_topic"
            elif publish and base in others:
                errors[CONF_MQTT_BASE_TOPIC] = "base_topic_in_use"
            elif battery and not secret:
                errors[CONF_MQTT_SECRET] = "secret_required"
            else:
                old = opts.get(CONF_MQTT_BASE_TOPIC) or DEFAULT_MQTT_BASE_TOPIC
                if opts.get(CONF_MQTT_PUBLISH) and (not publish or base != old) and old not in others:
                    # Imported only when it was on.
                    from .mqtt_bridge import async_clear  # noqa: PLC0415

                    await async_clear(self.hass, old)
                options = {**opts, CONF_MQTT_PUBLISH: publish, CONF_MQTT_BASE_TOPIC: base,
                           CONF_MQTT_COMMANDS: commands, CONF_MQTT_BATTERY_COMMANDS: battery}
                options.pop(CONF_MQTT_SECRET, None)
                if secret:
                    options[CONF_MQTT_SECRET] = secret
                return self.async_create_entry(data=options)
        base = opts.get(CONF_MQTT_BASE_TOPIC)
        if not base:
            base, n = DEFAULT_MQTT_BASE_TOPIC, 1
            while base in others:
                n += 1
                base = f"{DEFAULT_MQTT_BASE_TOPIC}_{n}"
        return self.async_show_form(
            step_id="mqtt",
            data_schema=vol.Schema({
                vol.Required(CONF_MQTT_PUBLISH, default=bool(opts.get(CONF_MQTT_PUBLISH, False))): bool,
                vol.Required(CONF_MQTT_BASE_TOPIC, default=base): str,
                vol.Required(CONF_MQTT_COMMANDS, default=bool(opts.get(CONF_MQTT_COMMANDS, False))): bool,
                vol.Required(CONF_MQTT_BATTERY_COMMANDS,
                             default=bool(opts.get(CONF_MQTT_BATTERY_COMMANDS, False))): bool,
                # Suggested, so it stays unless changed; clearing it removes it.
                vol.Optional(CONF_MQTT_SECRET, description={
                    "suggested_value": opts.get(CONF_MQTT_SECRET) or ""}): PASSWORD,
            }),
            errors=errors,
        )

    async def async_step_cloud_backup(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Which cloud backup to use, and in what order when there are two:
        the Tesla account linked here (Owner API) and the Fleet API sign-in
        made here (Tesla Fleet or Teslemetry)."""
        if user_input is not None:
            return self.async_create_entry(
                data={**self.config_entry.options, CONF_CLOUD_BACKENDS: user_input[CONF_CLOUD_BACKENDS]})
        owner = bool(self.config_entry.data.get(CONF_OWNERS_EMAIL))
        fleet_in = fleet.signed_in(self.config_entry.data)
        current = cloud_choice(self.config_entry.data, self.config_entry.options)
        choices = [choice for choice, names in CLOUD_CHOICES.items()
                   if (owner or BACKEND_OWNER not in names) and (fleet_in or BACKEND_FLEET not in names)]
        if self.config_entry.data.get(CONF_CONNECTION_MODE) == MODE_CLOUD:
            choices.remove(CLOUD_NONE)  # cloud only can't do without
        if current not in choices:
            # E.g. set up through the Tesla Fleet integration before 2.6:
            # keep showing what is set.
            choices.append(current)
        return self.async_show_form(
            step_id="cloud_backup",
            data_schema=vol.Schema({vol.Required(CONF_CLOUD_BACKENDS, default=current): SelectSelector(
                SelectSelectorConfig(options=choices, translation_key="cloud_backends",
                                     mode=SelectSelectorMode.LIST))}),
            description_placeholders={
                "owner": "linked" if owner else "not linked",
                "fleet": fleet.provider_label(self.config_entry.data.get(CONF_FLEET_PROVIDER))
                if fleet_in else "not signed in",
            },
        )

    def _options_with(self, table: dict[str, str]) -> dict[str, Any]:
        """The options after the account changed: a cloud backup choice that
        was set is adjusted to add or drop the Owner API."""
        options = dict(self.config_entry.options)
        choice = options.get(CONF_CLOUD_BACKENDS)
        if choice in table:
            options[CONF_CLOUD_BACKENDS] = table[choice]
        return options

    async def async_step_link_account(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._din = self.config_entry.unique_id
        return await self.async_step_login()

    async def _async_logged_in(self, site: tesla_cloud.EnergySite) -> ConfigFlowResult:
        return self._save(data={**self.config_entry.data, **self._account_data(site)},
                          options=self._options_with(CLOUD_WITH_OWNER))

    def _save(self, data: dict[str, Any], options: dict[str, Any]) -> ConfigFlowResult:
        """Data and options in one update, so the single reload it starts sees
        both (two updates reloaded with the account but the old cloud choice)."""
        self.hass.config_entries.async_update_entry(self.config_entry, data=data, options=options)
        return self.async_create_entry(data=options)

    async def _async_forget_owner_account(self) -> None:
        """Remove the saved tokens of the Tesla account linked to this entry."""
        data = self.config_entry.data
        await _async_forget_signin(self.hass, self.config_entry.entry_id, data.get(CONF_OWNERS_EMAIL) or "",
                                   data.get(CONF_OWNERS_AUTHPATH) or "")

    async def async_step_unlink_account(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Stop using one cloud backup: the Owner API (the Tesla account linked
        here is removed) or the Fleet API (its sign-in here is removed)."""
        in_use = self._backups_in_use()
        if user_input is not None:
            if user_input[CONF_BACKUP] == BACKEND_FLEET:
                data = {k: v for k, v in self.config_entry.data.items() if k not in FLEET_DATA_KEYS}
                return self._save(data=data, options=self._options_with(CLOUD_WITHOUT_FLEET))
            await self._async_forget_owner_account()
            data = {k: v for k, v in self.config_entry.data.items()
                    if k not in (CONF_OWNERS_EMAIL, CONF_OWNERS_AUTHPATH, CONF_SITE_ID)}
            return self._save(data=data, options=self._options_with(CLOUD_WITHOUT_OWNER))
        return self.async_show_form(
            step_id="unlink_account",
            data_schema=vol.Schema({vol.Required(CONF_BACKUP, default=in_use[0]): SelectSelector(
                SelectSelectorConfig(options=in_use, translation_key="cloud_backends",
                                     mode=SelectSelectorMode.LIST))}),
        )
