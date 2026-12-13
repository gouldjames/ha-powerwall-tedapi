"""Fixtures: a fake Powerwall so no test talks to a real one.

FakePowerwall is shaped like pypowerwall's client, which aiopytedapi's
Powerwall follows call for call: the signed connection refuses to start
without a password, Powerwall 3 vitals use the PVAC_*_A..F field names, and
an unset export rule in the gateway config reads as "battery_ok". The
integration reaches it through FakeLibraryPowerwall (aiopytedapi.Powerwall's
awaited calls) and FakeSite (aiopytedapi's Owner API site client)."""
from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

DIN = "1707000-11-J--TG0123456789AB"


# The real ones, for tests of the cloud backup's own client (the fake_powerwall
# fixture replaces them).
REAL_SITE_CLIENT = __import__("aiopytedapi.cloud", fromlist=["EnergySiteClient"]).EnergySiteClient
REAL_LOAD_TOKEN = __import__("aiopytedapi.cloud", fromlist=["load_token"]).load_token
REAL_LOAD_KEY = __import__("custom_components.tesla_tedapi.extras", fromlist=["load_key"]).load_key


def tesla_http(handler):
    """Patch for tesla_cloud's calls to Tesla: its HTTP client answers from
    handler(request) -> httpx.Response, without a network."""
    import httpx

    async def open_client(**kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    return patch("aiopytedapi.cloud.open_client", open_client)

# A Tesla tariff as get_tariff returns it (read format, "v1"): free 11-14,
# peak 16-23, shoulder otherwise; 2c feed-in at peak.
TARIFF = {
    "name": "ZeroHero", "utility": "GloBird", "code": "GB-ZH",
    "seasons": {"Year": {"fromMonth": 1, "toMonth": 12, "fromDay": 1, "toDay": 31, "tou_periods": {
        "OFF_PEAK": [{"fromDayOfWeek": 0, "toDayOfWeek": 6, "fromHour": 11, "fromMinute": 0,
                      "toHour": 14, "toMinute": 0}],
        "ON_PEAK": [{"fromDayOfWeek": 0, "toDayOfWeek": 6, "fromHour": 16, "fromMinute": 0,
                     "toHour": 23, "toMinute": 0}],
        "PARTIAL_PEAK": [{"fromDayOfWeek": 0, "toDayOfWeek": 6, "fromHour": 23, "fromMinute": 0,
                          "toHour": 11, "toMinute": 0},
                         {"fromDayOfWeek": 0, "toDayOfWeek": 6, "fromHour": 14, "fromMinute": 0,
                          "toHour": 16, "toMinute": 0}]}}},
    "energy_charges": {"ALL": {"ALL": 0}, "Year": {"OFF_PEAK": 0.0, "ON_PEAK": 0.583, "PARTIAL_PEAK": 0.44}},
    "sell_tariff": {"energy_charges": {"ALL": {"ALL": 0},
                                       "Year": {"OFF_PEAK": 0.0, "ON_PEAK": 0.02, "PARTIAL_PEAK": 0.0}}},
}


# The SHA-256 of the gateway's TLS certificate (FakeGateway.certs).
CERT = "c" * 64


class FakePowerwall:
    """The Powerwall behind the fakes: the gateway (local) or the site in
    the Tesla cloud (cloudmode)."""

    instances: list[FakePowerwall] = []
    fail_local = False
    # Only the signed (v1r) client fails: the gateway refuses the key, while
    # the Wi-Fi password client still works (2.9.0).
    fail_signed = False
    # The signed client has failed over to the Wi-Fi fallback address.
    lan_failed = False
    soe = 52.5  # raw gateway scale -> 50.0 on the app scale
    tedapi_mode = "v1r"
    alert_list = ["SystemConnectedToGrid"]
    # The export rule in the gateway's own config (None = not set).
    export_rule: str | None = "pv_only"
    # site_info.disallow_charge_from_grid_with_solar_installed (None = not set,
    # which pypowerwall reports as grid charging allowed).
    grid_charging_disallow: bool | None = True
    # Cloud reads that log in but return nothing (a rejected token).
    cloud_reads_fail = False
    # site_info components.non_export_configured (Owner API): pypowerwall then
    # reports "never" whatever the export rule is.
    non_export_configured = False
    # Owner API site values (cloud) and gateway backup events (local).
    storm_capable = True
    backup_events: dict | None = None
    extra_packs: dict[str, dict] = {}
    # What the gateway says about the signed client's key, when set:
    # key_unknown, pending_verification (it then refuses every call).
    v1r_flags: dict[str, bool] | None = None
    # The gateway config's battery_blocks (several Powerwall 3s).
    battery_blocks: list[dict] = []
    # A gateway that answers a signed connection without the customer login
    # with "log in first" (aiopytedapi 0.3.2).
    login_required = False
    # on_grid_solar_curtailment_enabled: kept in site_info only while on.
    curtailment = False
    config_writes_ok = True
    grid = "UP"
    # Grid commands: answered by the gateway, and the contactor actually moves.
    contactor_answers = True
    contactor_moves = True
    # Cloud tariff: what get_tariff returns; tariff_applied (if set) is what
    # Tesla stores after a write instead of the written tariff.
    tariff: dict | None = None
    tariff_applied: dict | None = None
    tariff_writes_ok = True

    def __init__(self, host: str = "", cloudmode: bool = False, **kwargs: Any) -> None:
        self.kwargs = {"host": host, "cloudmode": cloudmode, **kwargs}
        self.mode = "cloud" if cloudmode else "local"
        no_login = kwargs.get("customer_login") is False
        if no_login and (kwargs.get("password") or not kwargs.get("din")):
            raise ValueError("customer_login=False takes the DIN and no customer password")
        if (not cloudmode and kwargs.get("rsa_key_path") and not no_login
                and not (kwargs.get("password") or kwargs.get("gw_pwd"))):
            raise ValueError("the signed connection needs the customer password or the gateway Wi-Fi password")
        self.client = SimpleNamespace(tedapi=SimpleNamespace(get_config=self._config,
                                                             _write_config=self._write_config),
                                      get_site_config=self._site_config,
                                      get_site_power=self._site_power,
                                      site=SimpleNamespace(api=self._site_api),
                                      pwcachetime={})
        self.client.tedapi.lan_failed = FakePowerwall.lan_failed
        self.tedapi_mode = None if cloudmode else (
            "v1r" if kwargs.get("rsa_key_path") else "full")
        if not cloudmode and FakePowerwall.fail_local:
            raise ConnectionError("unreachable")
        if not cloudmode and FakePowerwall.fail_signed and kwargs.get("rsa_key_path"):
            raise ConnectionError("key refused")
        self.settings = {"mode": "self_consumption", "reserve": 20.0,
                         "grid_charging": False, "grid_export": "never"}
        self.dispatches: list[tuple[float, int]] = []
        self.resumes = 0
        self.writes: list[tuple[str, Any]] = []
        FakePowerwall.instances.append(self)

    # reads
    def power(self):
        return {"solar": 3000.0, "battery": -500.0, "site": 100.0, "load": 2600.0}

    def level(self):
        return FakePowerwall.soe

    def grid_status(self):
        return FakePowerwall.grid

    def _config(self, force=False):
        site_info = {"backup_reserve_percent": 24.0}
        if FakePowerwall.export_rule is not None:
            site_info["customer_preferred_export_rule"] = FakePowerwall.export_rule
        if FakePowerwall.grid_charging_disallow is not None:
            site_info["disallow_charge_from_grid_with_solar_installed"] = FakePowerwall.grid_charging_disallow
        if FakePowerwall.curtailment:
            site_info["on_grid_solar_curtailment_enabled"] = True
        return {"site_info": site_info, "default_real_mode": "self_consumption",
                "battery_blocks": FakePowerwall.battery_blocks}

    def _write_config(self, updates):
        """pypowerwall's signed read-modify-write of config.json."""
        self.writes.append(("config", updates))
        if not FakePowerwall.config_writes_ok:
            return False
        if "site_info.on_grid_solar_curtailment_enabled" in updates:
            FakePowerwall.curtailment = bool(updates["site_info.on_grid_solar_curtailment_enabled"])
        return True

    def _site_config(self, force=False):
        """The Owner API site_info."""
        if FakePowerwall.cloud_reads_fail:
            return None
        return {"response": {
            "default_real_mode": self.settings["mode"],
            "backup_reserve_percent": self.settings["reserve"],
            "user_settings": {"storm_mode_enabled": self.settings.get("storm", False)},
            "components": {
                "disallow_charge_from_grid_with_solar_installed": not self.settings["grid_charging"],
                "customer_preferred_export_rule": self.settings["grid_export"],
                "non_export_configured": FakePowerwall.non_export_configured,
                "storm_mode_capable": FakePowerwall.storm_capable,
                "grid_services_enabled": False,
                "off_grid_vehicle_charging_reserve_supported": False}}}

    def _site_power(self, force=False):
        if FakePowerwall.cloud_reads_fail:
            return None
        return {"response": {"storm_mode_active": False, "grid_services_active": False}}

    def _site_api(self, name, **kwargs):
        """TeslaPy Battery.api (Owner API commands)."""
        self.writes.append((name, kwargs))
        if name == "STORM_MODE_SETTINGS":
            self.settings["storm"] = kwargs["enabled"]
        return {"response": {"code": 201, "message": "Updated"}}

    # local backup events (signed v1r)
    def get_backup_events(self):
        return FakePowerwall.backup_events

    def schedule_max_backup(self, duration_seconds=7200):
        import time  # noqa: PLC0415
        self.writes.append(("max_backup", duration_seconds))
        FakePowerwall.backup_events = {"manual_backup": {
            "start_time": int(time.time()) - 1, "duration_seconds": duration_seconds}, "backup_events": []}
        return True

    def cancel_max_backup(self):
        self.writes.append(("max_backup", None))
        FakePowerwall.backup_events = {"manual_backup": None, "backup_events": []}
        return True

    def vitals(self):
        # Shape of pypowerwall's TEDAPI vitals for a Powerwall 3 (get_pw3_vitals).
        return {
            "TEPINV--1707000-11-J--TG0123456789AB": {"PINV_Fout": 50.01, "PINV_Vout": 241.2,
                                                     "PCH_AmbientTemp": 25.0, "PCH_heatsinkTemp": 30.0,
                                                     "PCH_FanSpeed_A": 1395, "PCH_FanSpeed_B": 1397,
                                                     "PCH_FanDuty_A": 19.1, "PCH_FanDuty_B": 19.1},
            "TEPOD--1707000-11-J--TG0123456789AB": {"POD_nom_full_pack_energy": 13900,
                                                    "POD_nom_energy_remaining": 7000,
                                                    "HVP_PackTempMax": 24.0, "HVP_PackTempMin": 22.0},
            **FakePowerwall.extra_packs,
            "PVAC--1707000-11-J--TG0123456789AB": {
                "PVAC_PvState_A": "PV_Active", "PVAC_PVMeasuredVoltage_A": 380.4,
                "PVAC_PVCurrent_A": 5.21, "PVAC_PVMeasuredPower_A": 1982.0,
                "PVAC_PvState_B": "Pv_Standby", "PVAC_PVMeasuredVoltage_B": 0.0,
                "PVAC_PVCurrent_B": 0.0, "PVAC_PVMeasuredPower_B": 0.0,
                # Unused input: standing voltage, standby.
                "PVAC_PvState_C": "Pv_Standby", "PVAC_PVMeasuredVoltage_C": 15,
                "PVAC_PVCurrent_C": 0, "PVAC_PVMeasuredPower_C": 0,
                "PVAC_Fout": 50.0, "PVAC_Pout": 1982.0,
            },
        }

    def version(self):
        return "26.34.1 dcee474d"

    def din(self):
        return DIN

    def poll(self, path):
        return {"site": {"instant_power": 100.0, "energy_imported": 1_000_000, "energy_exported": 2_000_000},
                "battery": {"instant_power": -500.0, "energy_imported": 500_000, "energy_exported": 450_000},
                "solar": {"instant_power": 3000.0, "energy_exported": 3_000_000},
                "load": {"instant_power": 2600.0, "energy_imported": 1_500_000}}

    def system_status(self):
        return {"nominal_full_pack_energy": 13900, "nominal_energy_remaining": 7000}

    def status(self):
        return {"start_time": "2026-10-22 07:26:37 +1030"}

    def alerts(self):
        return list(FakePowerwall.alert_list)

    def get_time_remaining(self):
        return 12.5

    def _cloud_down(self):
        return self.mode == "cloud" and FakePowerwall.cloud_reads_fail

    def get_mode(self):
        return None if self._cloud_down() else self.settings["mode"]

    def get_reserve(self):
        return None if self._cloud_down() else self.settings["reserve"]

    def get_grid_charging(self):
        if self.mode == "cloud":
            return None if self._cloud_down() else self.settings["grid_charging"]
        disallow = FakePowerwall.grid_charging_disallow
        return True if disallow is None else not disallow  # as pypowerwall

    def get_grid_export(self):
        if self.mode == "cloud":
            if FakePowerwall.non_export_configured:
                return "never"  # as pypowerwall's cloud client
            return None if self._cloud_down() else self.settings["grid_export"]
        return FakePowerwall.export_rule or "battery_ok"

    def get_tariff(self, force=False):
        if self.mode != "cloud":
            return {}  # pypowerwall's TEDAPI mock
        if FakePowerwall.cloud_reads_fail:
            return None
        import copy  # noqa: PLC0415
        return copy.deepcopy(FakePowerwall.tariff)

    def set_tariff(self, tou_settings, jsonformat=False):
        self.writes.append(("tariff", tou_settings))
        if self.mode != "cloud" or not FakePowerwall.tariff_writes_ok:
            return None
        FakePowerwall.tariff = FakePowerwall.tariff_applied or tou_settings["tariff_content_v2"]
        return {"Message": "Updated", "Code": 201}

    # writes
    def set_mode(self, mode):
        self.writes.append(("mode", mode))
        self.settings["mode"] = mode
        return {"ok": True}

    def set_reserve(self, level):
        self.writes.append(("reserve", level))
        self.settings["reserve"] = level
        return {"ok": True}

    def set_grid_charging(self, mode):
        self.writes.append(("grid_charging", mode))
        self.settings["grid_charging"] = mode
        if self.mode == "local":
            FakePowerwall.grid_charging_disallow = not mode
        return {"ok": True}

    def set_grid_export(self, mode):
        self.writes.append(("grid_export", mode))
        self.settings["grid_export"] = mode
        if self.mode == "local":
            FakePowerwall.export_rule = mode
        return {"ok": True}

    def dispatch_battery_power(self, power_watts, duration_seconds):
        self.dispatches.append((power_watts, duration_seconds))
        return {"accepted": True}

    def resume_battery_operation(self):
        self.resumes += 1
        return {"accepted": True}

    # grid contactor (signed v1r)
    def go_off_grid(self, confirm=False):
        assert confirm is True
        self.writes.append(("island", 6))
        if FakePowerwall.contactor_moves:
            FakePowerwall.grid = "DOWN"
        return {"mode": 6, "force": True, "result": 1} if FakePowerwall.contactor_answers else None

    def reconnect_grid(self):
        self.writes.append(("island", 1))
        if FakePowerwall.contactor_moves:
            FakePowerwall.grid = "SYNCING"
        return {"mode": 1, "force": False, "result": 1} if FakePowerwall.contactor_answers else None


class FakeLibraryPowerwall:
    """Stands in for aiopytedapi.Powerwall (client.py): its awaited calls
    answer from a FakePowerwall, which the tests set up, patch and inspect."""

    def __init__(self, session, host: str = "", *, key=None, **kwargs: Any) -> None:
        if key is not None:
            kwargs["rsa_key_path"] = key.path
        self.fake = FakePowerwall(host=host, **kwargs)

    @property
    def tedapi_mode(self) -> str:
        return self.fake.tedapi_mode

    @property
    def lan_failed(self) -> bool:
        return self.fake.client.tedapi.lan_failed

    def _refuse_key(self) -> None:
        from aiopytedapi import CustomerLoginRequiredError, KeyNotAuthorizedError, KeyPendingVerificationError

        if FakePowerwall.login_required and self.fake.kwargs.get("customer_login") is False:
            raise CustomerLoginRequiredError("the gateway asked for the customer login (HTTP 403)")
        flags = FakePowerwall.v1r_flags or {}
        if flags.get("pending_verification"):
            raise KeyPendingVerificationError("the key is registered but not verified yet", "fingerprint")
        if flags.get("key_unknown"):
            raise KeyNotAuthorizedError("the gateway does not accept this key", "fingerprint")

    async def get_config(self, force: bool = False):
        self._refuse_key()
        return self.fake.client.tedapi.get_config()

    async def write_config(self, updates):
        self._refuse_key()
        return self.fake.client.tedapi._write_config(updates)

    def __getattr__(self, name: str):
        getattr(self.fake, name)  # AttributeError for a call the fake doesn't know

        async def call(*args: Any, **kwargs: Any):
            self._refuse_key()
            return getattr(self.fake, name)(*args, **kwargs)

        return call


class FakeSite:
    """Stands in for aiopytedapi.cloud.EnergySiteClient (the Owner API cloud
    backup), over a FakePowerwall in cloud mode: its settings, its writes and
    what its Owner API answers (_site_config, _site_power)."""

    def __init__(self, api, *, site_id=None, **kwargs: Any) -> None:
        self.api = api
        self.fake = FakePowerwall(cloudmode=True, siteid=site_id)

    async def connect(self):
        return None

    @staticmethod
    def _response(data, what: str) -> dict:
        from aiopytedapi.cloud import CloudResponseError

        if not data:
            raise CloudResponseError(f"the {what} answer has no response object")
        return data["response"]

    @staticmethod
    def _accepted(result):
        from aiopytedapi.cloud import CloudCommandError

        if result is None:
            raise CloudCommandError("Tesla did not accept the change", None)
        return result

    async def get_site_info(self, force=False):
        return self._response(self.fake.client.get_site_config(), "site_info")

    async def get_live_status(self, force=False):
        return self._response(self.fake.client.get_site_power(), "live_status")

    async def get_tariff(self, force=False):
        from aiopytedapi.cloud import CloudResponseError

        tariff = self.fake.get_tariff(force=force)
        if tariff is None:
            raise CloudResponseError("the tariff answer is not an object")
        return tariff

    async def set_mode(self, mode):
        return self._accepted(self.fake.set_mode(mode))

    async def set_reserve(self, percent):
        return self._accepted(self.fake.set_reserve(percent))

    async def set_grid_charging(self, enabled):
        return self._accepted(self.fake.set_grid_charging(enabled))

    async def set_grid_export(self, rule):
        return self._accepted(self.fake.set_grid_export(rule))

    async def set_storm_watch(self, enabled):
        return self.fake._site_api("STORM_MODE_SETTINGS", enabled=enabled)["response"]

    async def set_off_grid_reserve(self, percent):
        return self.fake._site_api("OFF_GRID_VEHICLE_CHARGING_RESERVE",
                                   off_grid_vehicle_charging_reserve_percent=percent)["response"]

    async def set_tariff(self, tou_settings):
        return self._accepted(self.fake.set_tariff(tou_settings))


class FakeHttp:
    """The HTTP client for Tesla: nothing is sent through it."""

    closed = 0

    async def aclose(self) -> None:
        FakeHttp.closed += 1


def saved_token(path: str, email: str | None = None):
    """Stands in for aiopytedapi.cloud.load_token: every account has a token
    that is good for hours."""
    import time

    from aiopytedapi.cloud import SSO_BASE_URL, OwnerToken

    return email, OwnerToken(access_token="access", refresh_token="refresh",
                             expires_at=int(time.time()) + 8 * 3600), SSO_BASE_URL


async def open_fake_http(**kwargs: Any) -> FakeHttp:
    return FakeHttp()


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


class CloudNet:
    """Whether Tesla's servers answer the cloud backup's reachability check
    (cloud.reachable), and which addresses it checked."""

    up = True
    checked: list[str] = []


@pytest.fixture(autouse=True)
def cloud_net():
    """No test reaches the internet: the reachability check answers CloudNet.up."""
    CloudNet.up, CloudNet.checked = True, []

    def reachable(url: str) -> bool:
        CloudNet.checked.append(url)
        return CloudNet.up

    with patch("custom_components.tesla_tedapi.cloud.reachable", reachable):
        yield CloudNet


@pytest.fixture(autouse=True)
def no_tariff_readback_waits():
    """Read a written tariff back twice, without the real 25 s of waits."""
    with patch("custom_components.tesla_tedapi.coordinator.TARIFF_READBACK_WAITS", (0, 0)):
        yield


@pytest.fixture(autouse=True)
def fake_powerwall():
    FakePowerwall.instances = []
    FakePowerwall.fail_local = False
    FakePowerwall.fail_signed = False
    FakePowerwall.lan_failed = False
    FakePowerwall.soe = 52.5
    FakePowerwall.alert_list = ["SystemConnectedToGrid"]
    FakePowerwall.export_rule = "pv_only"
    FakePowerwall.grid_charging_disallow = True
    FakePowerwall.cloud_reads_fail = False
    FakePowerwall.non_export_configured = False
    FakePowerwall.storm_capable = True
    FakePowerwall.backup_events = {"manual_backup": None, "backup_events": []}
    FakePowerwall.extra_packs = {}
    FakePowerwall.v1r_flags = None
    FakePowerwall.battery_blocks = []
    FakePowerwall.login_required = False
    FakePowerwall.curtailment = False
    FakePowerwall.config_writes_ok = True
    FakePowerwall.grid = "UP"
    FakePowerwall.contactor_answers = True
    FakePowerwall.contactor_moves = True
    FakePowerwall.tariff = copy.deepcopy(TARIFF)
    FakePowerwall.tariff_applied = None
    FakePowerwall.tariff_writes_ok = True
    FakeHttp.closed = 0
    with patch("custom_components.tesla_tedapi.client.Powerwall", FakeLibraryPowerwall), \
            patch("custom_components.tesla_tedapi.client.load_key",
                  lambda path: SimpleNamespace(path=path, public_key_der=b"this-key")), \
            patch("aiopytedapi.cloud.EnergySiteClient", FakeSite), \
            patch("aiopytedapi.cloud.load_token", saved_token), \
            patch("aiopytedapi.cloud.open_client", open_fake_http):
        yield FakePowerwall


class FakeGateway:
    """Stands in for the gateway's customer login (gateway.py)."""

    password = "ABCDE12345"
    reachable = True
    din = DIN
    # Whether the gateway answers at all when the local client's connection fails
    # (gateway.answers): no, unless a test says so.
    answers = False


@pytest.fixture(autouse=True)
def fake_gateway():
    from custom_components.tesla_tedapi import gateway

    FakeGateway.password, FakeGateway.reachable, FakeGateway.din = "ABCDE12345", True, DIN
    FakeGateway.answers = False
    # A Backup Gateway 1: its customer login takes the full password.
    FakeGateway.gateway1 = False
    # Whether the gateway takes only the full password, without being a
    # Backup Gateway 1 (some Powerwall 2 gateways).
    FakeGateway.full_only = False
    # A customer password the owner changed: only it logs in (2.8.2, #23).
    FakeGateway.customer = ""
    FakeGateway.part_number = None
    FakeGateway.locked = False
    # Firmware that no longer takes the default customer password (the last
    # 5 characters): it says "default password not supported" (2.9.1).
    FakeGateway.default_refused = False
    FakeGateway.logins: list[str] = []
    # The Powerwall's own Wi-Fi (gateway.check_wifi_password): None = no
    # answer there (Home Assistant isn't on it), else the password it takes.
    FakeGateway.wifi = None
    FakeGateway.wifi_checks: list[str] = []
    # The TLS certificate (its SHA-256) each address presents: CERT unless
    # a test says otherwise (None: no answer).
    FakeGateway.certs: dict[str, str | None] = {}
    FakeGateway.cert_checks: list[str] = []

    def login(host, gw_pwd, full=False):
        if not FakeGateway.reachable:
            raise gateway.GatewayUnreachable("no route")
        if FakeGateway.locked:
            raise gateway.GatewayLocked("too many login attempts")
        sent = gateway.customer_password(gw_pwd, full)
        FakeGateway.logins.append(sent)
        if FakeGateway.default_refused and sent == gateway.customer_password(FakeGateway.password):
            raise gateway.GatewayDefaultPasswordRefused("HTTP 401, default password not supported")
        expected = FakeGateway.customer or gateway.customer_password(
            FakeGateway.password, FakeGateway.gateway1 or FakeGateway.full_only)
        if sent != expected:
            raise gateway.GatewayPasswordRejected
        return "token"

    def din(host, gw_pwd, full=False):
        login(host, gw_pwd, full)
        return FakeGateway.din

    def login_any(host, gw_pwd, full=False):
        return gateway._with_full_password(login, host, gw_pwd, full)

    def din_any(host, gw_pwd, full=False):
        return gateway._with_full_password(din, host, gw_pwd, full)

    def wifi_din(host, gw_pwd):
        FakeGateway.wifi_checks.append(host)
        if FakeGateway.wifi is None:
            raise gateway.GatewayUnreachable("no route")
        if gw_pwd != FakeGateway.wifi:
            raise gateway.GatewayPasswordRejected("HTTP 403, Wi-Fi password")
        return FakeGateway.din

    def check_wifi_password(host, gw_pwd):
        wifi_din(host, gw_pwd)

    def cert_fingerprint(host, timeout=None):
        FakeGateway.cert_checks.append(host)
        return FakeGateway.certs.get(host, CERT)

    with patch.object(gateway, "login", login), patch.object(gateway, "din", din), \
            patch.object(gateway, "check_wifi_password", check_wifi_password), \
            patch.object(gateway, "wifi_din", wifi_din), \
            patch.object(gateway, "login_any", login_any), patch.object(gateway, "din_any", din_any), \
            patch.object(gateway, "answers", lambda host: FakeGateway.answers), \
            patch.object(gateway, "full_password_login", lambda host: FakeGateway.gateway1), \
            patch.object(gateway, "part_number", lambda host: FakeGateway.part_number), \
            patch.object(gateway, "cert_fingerprint", cert_fingerprint):
        yield FakeGateway


def local(fake) -> FakePowerwall:
    return [p for p in fake.instances if p.mode == "local"][-1]


def cloud(fake) -> FakePowerwall | None:
    found = [p for p in fake.instances if p.mode == "cloud"]
    return found[-1] if found else None


# ---- Fleet API (Tesla Fleet / Teslemetry sign-in made here) ----

# A Teslemetry sign-in made here (the simplest kind: a fixed token).
TESLEMETRY = {"fleet_provider": "teslemetry", "fleet_site_id": 42, "fleet_server": "https://api.teslemetry.com",
              "fleet_token": "tm-token"}
SCOPES = ["energy_cmds", "energy_device_data", "offline_access", "openid", "user_data"]

# site_info for a Powerwall 3 (shape from a real site, serials replaced).
SITE_INFO = {
    "id": "STE20240101-00001",
    "default_real_mode": "self_consumption",
    "backup_reserve_percent": 5,
    "components": {
        "battery": True,
        "gateway": "teg",
        "customer_preferred_export_rule": "never",
        "disallow_charge_from_grid_with_solar_installed": True,
        "non_export_configured": True,
        "storm_mode_capable": True,
        "grid_services_enabled": False,
        "off_grid_vehicle_charging_reserve_supported": False,
        "gateways": [{"din": DIN, "part_number": "1707000-11-J", "part_name": "Powerwall 3"}],
    },
    "user_settings": {"storm_mode_enabled": False},
}


class FakeFleetServer:
    """The Fleet API (or Teslemetry) behind FleetApi.request."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.info: dict[str, Any] = copy.deepcopy(SITE_INFO)
        self.live: dict[str, Any] = {"island_status": "on_grid", "storm_mode_active": False}
        self.scopes: list[str] | None = list(SCOPES)
        self.region: str | None = None  # Teslemetry's metadata region
        self.sites = [{"energy_site_id": 42, "gateway_id": DIN, "site_name": "Home"}]
        self.tariff: dict | None = None
        self.fail: Exception | None = None
        self.hang = False

    @property
    def posts(self) -> list[tuple[str, Any]]:
        return [(path.split("/", 4)[-1], body) for method, path, body in self.calls if method == "POST"]

    @property
    def reads(self) -> list[str]:
        return [path.rsplit("/", 1)[-1] for method, path, _ in self.calls if method == "GET"]

    async def request(self, api: Any, method: str, path: str, body: Any = None) -> Any:
        self.calls.append((method, path, body))
        if self.hang:
            await asyncio.sleep(30)
        if self.fail is not None:
            raise self.fail
        if path == "api/1/products":
            return {"response": self.sites}
        if path == "api/metadata":
            return {**({"scopes": self.scopes} if self.scopes is not None else {}),
                    **({"region": self.region} if self.region else {})}
        if path.endswith("/site_info"):
            return {"response": {**self.info, **({"tariff_content_v2": self.tariff} if self.tariff else {})}}
        if path.endswith("/live_status"):
            return {"response": self.live}
        if path.endswith("/time_of_use_settings"):
            self.tariff = body["tou_settings"]["tariff_content_v2"]
        return {"response": {"code": 201, "message": "Updated"}}


@pytest.fixture
def fleet():
    """The Fleet API behind a sign-in made here (FleetApi.request replaced)."""
    server = FakeFleetServer()

    async def request(api, method, path, body=None):
        return await server.request(api, method, path, body)

    with patch("custom_components.tesla_tedapi.fleet.FleetApi.request", request):
        yield server


@pytest.fixture
def entity_registry_enabled_by_default():
    """Create every entity enabled, also those disabled by default."""
    from homeassistant.helpers.entity import Entity

    with patch.object(Entity, "entity_registry_enabled_default", True):
        yield


# ---- aiopytedapi (network status, site limits, calibration delay, keys) ----

class FakeTedapi:
    """Stands in for aiopytedapi.TedapiClient (extras.py). Class attributes
    set what the gateway answers; instances records the clients built."""

    instances: list[FakeTedapi] = []
    # Raised by get_network_status on the signed connection (a Powerwall 2).
    signed_network_error: Exception | None = None
    # Raised by every call on any connection (gateway unreachable).
    error: Exception | None = None
    calibration_supported = True
    calibration = (3, 0, 5)  # delays left, seconds left, max delays
    limits: dict[str, Any] = {"import": None, "export": 5}
    key_fail = False

    def __init__(self, signed: bool, host: str, password: str | None, din: str | None) -> None:
        self.signed_connection = signed
        self.host, self.password, self.din = host, password, din
        self.calls: list[tuple] = []
        FakeTedapi.instances.append(self)

    @classmethod
    def signed(cls, session, host, key, *, password=None, din=None, timeout=10.0):
        return cls(True, host, password, din)

    @classmethod
    def wifi(cls, session, password, *, host="192.168.91.1", din=None, timeout=10.0):
        return cls(False, host, password, din)

    @property
    def current_key(self) -> bytes | None:
        return b"this-key" if self.signed_connection else None

    def _call(self, name: str, *args: Any) -> None:
        self.calls.append((name, *args))
        if FakeTedapi.error is not None:
            raise FakeTedapi.error

    def _require_signed(self) -> None:
        from aiopytedapi import SignedConnectionRequired

        if not self.signed_connection:
            raise SignedConnectionRequired("signed only")

    async def get_network_status(self):
        from aiopytedapi import NetworkInterfaceStatus, NetworkStatus

        self._call("network")
        if self.signed_connection and FakeTedapi.signed_network_error is not None:
            raise FakeTedapi.signed_network_error
        return NetworkStatus(
            wifi=NetworkInterfaceStatus(enabled=True, active_route=True, connected_physical=True,
                                        connected_internet=True, connected_tesla=True,
                                        signal_strength_percent=61, device_state="NETWORK_DEVICE_STATE_READY",
                                        mac_address="02:00:00:00:00:01"),
            eth=NetworkInterfaceStatus(enabled=True),
            gsm=NetworkInterfaceStatus(enabled=True, connected_physical=True, connected_internet=True,
                                       connected_tesla=True, signal_strength_percent=40),
            wifi_ssid="HomeNet")

    async def get_authorized_clients(self):
        from datetime import UTC, datetime

        from aiopytedapi import AuthorizedClient, AuthorizedClients

        self._call("keys")

        def client(key: bytes, fp: str, state: str) -> AuthorizedClient:
            return AuthorizedClient(
                fingerprint=fp, type="AUTHORIZED_CLIENT_TYPE_CUSTOMER_MOBILE_APP", key_type="AUTHORIZED_KEY_TYPE_RSA",
                roles=("AUTHORIZATION_ROLE_CUSTOMER",), state=f"AUTHORIZED_CLIENT_STATE_{state}", verification="",
                authorized_by=None,
                added_time=datetime(2026, 11, 1, tzinfo=UTC), public_key=key, description="Phone")

        return AuthorizedClients(clients=(client(b"this-key", "a" * 64, "VERIFIED"),
                                          client(b"other", "b" * 64, "PENDING_VERIFICATION_TIMEOUT")))

    async def get_battery_calibration_delay_status(self):
        from aiopytedapi import CalibrationDelayStatus, NotSupportedError

        self._call("calibration")
        self._require_signed()
        if not FakeTedapi.calibration_supported:
            raise NotSupportedError(12, "not implemented")
        left, seconds, most = FakeTedapi.calibration
        return CalibrationDelayStatus(calibration_delays_left=left, calibration_delay_remaining_seconds=seconds,
                                      max_calibration_delays=most)

    async def delay_battery_calibration(self, hours: int) -> None:
        from aiopytedapi import NotSupportedError

        self._call("delay", hours)
        if not FakeTedapi.calibration_supported:
            raise NotSupportedError(12, "not implemented")
        left, _, most = FakeTedapi.calibration
        FakeTedapi.calibration = (left - 1, hours * 3600, most)

    def _limits(self):
        from aiopytedapi import SiteLimits

        return SiteLimits(import_limit_kw=FakeTedapi.limits["import"], export_limit_kw=FakeTedapi.limits["export"])

    async def get_site_limits(self):
        self._call("limits")
        return self._limits()

    async def set_import_limit(self, kilowatts):
        self._call("set_import", kilowatts)
        self._require_signed()
        FakeTedapi.limits["import"] = kilowatts
        return self._limits()

    async def set_export_limit(self, kilowatts):
        self._call("set_export", kilowatts)
        self._require_signed()
        FakeTedapi.limits["export"] = kilowatts
        return self._limits()

    async def remove_authorized_client(self, prefix: str, *, allow_current_key: bool = False) -> None:
        self._call("remove", prefix)
        if "a".startswith(prefix[:1]) and prefix == "a" * len(prefix):
            raise ValueError("refusing to remove the key this client signs with")
        if not ("b" * 64).startswith(prefix):
            raise ValueError("the fingerprint prefix matches 0 clients (need exactly 1)")


@pytest.fixture(autouse=True)
def fake_tedapi():
    FakeTedapi.instances = []
    FakeTedapi.signed_network_error = None
    FakeTedapi.error = None
    FakeTedapi.calibration_supported = True
    FakeTedapi.calibration = (3, 0, 5)
    FakeTedapi.limits = {"import": None, "export": 5}
    FakeTedapi.key_fail = False

    def load_key(path: str):
        if FakeTedapi.key_fail:
            raise OSError("no such file")
        return SimpleNamespace(public_key_der=b"this-key")

    with patch("custom_components.tesla_tedapi.extras.TedapiClient", FakeTedapi), \
            patch("custom_components.tesla_tedapi.extras.load_key", load_key):
        yield FakeTedapi
