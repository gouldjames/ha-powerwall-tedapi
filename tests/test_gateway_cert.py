"""A gateway seen at a new address (DHCP) is followed only if it presents the
TLS certificate recorded at its old address: a MAC can be copied, and the
gateway's password must never go to a device that can't show it's this
gateway."""
from __future__ import annotations

import hashlib
from unittest.mock import MagicMock, patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tesla_tedapi import config_flow, gateway
from custom_components.tesla_tedapi.const import DOMAIN, GATEWAY_CERT_TRIES
from custom_components.tesla_tedapi.diagnostics import async_get_config_entry_diagnostics

from .conftest import CERT, DIN
from .test_config_flow import PWD, SETUP, DhcpServiceInfo
from .test_storm import V1R, WIFI, _refresh, _setup

REAL_CERT_FINGERPRINT = gateway.cert_fingerprint
MAC = "aabbccddeeff"
NEW_IP = "192.168.1.60"


def _issue(hass: HomeAssistant, entry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"gateway_address_changed_{entry.entry_id}")


async def _discover(hass: HomeAssistant, data: dict) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data={
        "connection_mode": "v1r", "host": "192.168.1.50", "gw_pwd": PWD, "rsa_key_path": "/k",
        "macs": [MAC], **data})
    entry.add_to_hass(hass)
    with patch(SETUP, return_value=True), patch.object(config_flow, "_check_gateway") as check:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_DHCP},
            data=DhcpServiceInfo(ip=NEW_IP, hostname="teslapw_abcdef", macaddress=MAC))
    check.assert_not_called()
    assert result["reason"] == "already_configured"
    return entry


@pytest.mark.parametrize(("pinned", "shown", "checked"), [
    (None, CERT, False),  # none recorded yet: nothing to compare with
    (CERT, "d" * 64, True),  # another device (a copied MAC)
    (CERT, None, True),  # no answer at the new address
])
async def test_dhcp_not_followed_without_the_same_certificate(hass: HomeAssistant, fake_gateway, caplog, *,
                                                              pinned, shown, checked) -> None:
    fake_gateway.certs[NEW_IP] = shown
    entry = await _discover(hass, {"gateway_cert": pinned} if pinned else {})
    assert entry.data["host"] == "192.168.1.50"
    assert fake_gateway.logins == []  # no password sent anywhere
    assert (NEW_IP in fake_gateway.cert_checks) is checked
    issue = _issue(hass, entry)
    assert issue is not None and issue.translation_key == "gateway_address_changed"
    assert "not followed" in caplog.text and NEW_IP not in caplog.text and DIN not in caplog.text


async def test_dhcp_followed_with_the_same_certificate(hass: HomeAssistant, fake_gateway) -> None:
    entry = await _discover(hass, {"gateway_cert": CERT})
    assert entry.data["host"] == NEW_IP
    assert fake_gateway.cert_checks == [NEW_IP] and fake_gateway.logins == []
    assert _issue(hass, entry) is None


async def test_certificate_recorded_after_a_matching_reading(hass: HomeAssistant, fake_powerwall,
                                                             fake_gateway) -> None:
    """Recorded once per load, from the LAN address, without a reload; a new
    one (firmware update) replaces it at the next load. A reading there
    clears the address repair."""
    entry = await _setup(hass, V1R)
    assert entry.data["gateway_cert"] == CERT
    assert fake_gateway.cert_checks == ["192.168.1.50"]
    await _refresh(hass, entry)
    assert fake_gateway.cert_checks == ["192.168.1.50"]  # once per load
    ir.async_create_issue(hass, DOMAIN, f"gateway_address_changed_{entry.entry_id}", is_fixable=False,
                          severity=ir.IssueSeverity.WARNING, translation_key="gateway_address_changed",
                          translation_placeholders={"name": "Powerwall"})
    with patch("custom_components.tesla_tedapi.async_setup_entry") as setup:
        await _refresh(hass, entry)
    setup.assert_not_called()  # saved without a reload
    assert _issue(hass, entry) is None
    fake_gateway.certs["192.168.1.50"] = "e" * 64
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.data["gateway_cert"] == "e" * 64
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert "e" * 64 not in str(diagnostics)


async def test_certificate_tries_are_limited(hass: HomeAssistant, fake_powerwall, fake_gateway) -> None:
    fake_gateway.certs["192.168.1.50"] = None
    entry = await _setup(hass, V1R)
    for _ in range(GATEWAY_CERT_TRIES + 2):
        await _refresh(hass, entry)
    assert len(fake_gateway.cert_checks) == GATEWAY_CERT_TRIES
    assert "gateway_cert" not in entry.data


async def test_no_certificate_over_the_wifi_password(hass: HomeAssistant, fake_powerwall, fake_gateway) -> None:
    """Only the signed connection at the LAN address records it."""
    entry = await _setup(hass, WIFI)
    assert fake_gateway.cert_checks == [] and "gateway_cert" not in entry.data


def test_cert_fingerprint_reads_only_the_handshake() -> None:
    der = b"certificate"
    tls = MagicMock()
    tls.__enter__.return_value.getpeercert.return_value = der
    context = MagicMock()
    context.wrap_socket.return_value = tls
    with patch.object(gateway.socket, "create_connection", MagicMock()) as connect, \
            patch.object(gateway, "_context", return_value=context):
        assert REAL_CERT_FINGERPRINT("h") == hashlib.sha256(der).hexdigest()
        connect.assert_called_once_with(("h", 443), timeout=gateway.TIMEOUT)
        tls.__enter__.return_value.getpeercert.return_value = None
        assert REAL_CERT_FINGERPRINT("h") is None
    with patch.object(gateway.socket, "create_connection", side_effect=OSError("no route")):
        assert REAL_CERT_FINGERPRINT("h") is None
