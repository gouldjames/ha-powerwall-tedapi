"""The gateway's customer login (gateway.py, blocking) and the Tesla account
and key registration calls (tesla_cloud.py). No network: the gateway's
urlopen and the Tesla HTTP client are replaced."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import ssl
from unittest.mock import patch
import urllib.error
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives.asymmetric import rsa
import httpx
import pytest

from custom_components.tesla_tedapi import gateway, tesla_cloud

from .conftest import DIN, tesla_http

HOST = "192.168.91.1"


@pytest.fixture(autouse=True)
def fake_gateway():
    """Test the real gateway.py here (conftest replaces it everywhere else)."""


class FakeResponse(io.BytesIO):
    def __init__(self, status: int, body: bytes) -> None:
        super().__init__(body)
        self.status = status


def _urlopen(answers: dict[str, tuple[int, bytes] | Exception], seen: list):
    """urlopen that answers by path; records (path, body, headers)."""

    def urlopen(req, context=None, timeout=None):
        path = req.full_url.split(HOST, 1)[1]
        seen.append((path, json.loads(req.data) if req.data else None, dict(req.header_items())))
        answer = answers[path]
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "error", {}, io.BytesIO(body))
        return FakeResponse(status, body)

    return urlopen


def test_gateway_login_and_din() -> None:
    seen: list = []
    answers = {"/api/login/Basic": (200, b'{"token": "abc"}'), "/tedapi/din": (200, f" {DIN}\n".encode())}
    with patch("urllib.request.urlopen", _urlopen(answers, seen)):
        assert gateway.din(HOST, " xxxxxABCDE ") == DIN
    login, din = seen
    assert login[1]["username"] == "customer" and login[1]["password"] == "ABCDE"
    assert din[2]["Authorization"] == "Bearer abc"


def test_gateway_din_not_reported() -> None:
    answers = {"/api/login/Basic": (200, b'{"token": "abc"}'), "/tedapi/din": (404, b"not found")}
    with patch("urllib.request.urlopen", _urlopen(answers, [])):
        assert gateway.din(HOST, "ABCDE") is None


@pytest.mark.parametrize(("answer", "error"), [
    ((401, b""), gateway.GatewayPasswordRejected),
    ((403, b""), gateway.GatewayPasswordRejected),
    ((500, b""), gateway.GatewayUnreachable),
    ((200, b"<html>"), gateway.GatewayUnreachable),
    ((200, b"{}"), gateway.GatewayUnreachable),
    (OSError("no route"), gateway.GatewayUnreachable),
])
def test_gateway_login_failures(answer, error) -> None:
    with patch("urllib.request.urlopen", _urlopen({"/api/login/Basic": answer}, [])), pytest.raises(error):
        gateway.login(HOST, "ABCDE")


def test_gateway_ignores_its_certificate() -> None:
    ctx = gateway._context()
    assert ctx.check_hostname is False
    assert ctx.verify_mode == gateway.ssl.CERT_NONE


def test_start_login() -> None:
    login = tesla_cloud.start_login()
    parts = urlsplit(login.url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "auth.tesla.com", "/oauth2/v3/authorize")
    params = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert params["client_id"] == "ownerapi"
    assert params["redirect_uri"] == "tesla://auth/callback"
    assert params["scope"] == "openid email offline_access"
    assert params["state"] == login.state
    challenge = base64.urlsafe_b64encode(hashlib.sha256(login.code_verifier.encode()).digest()).rstrip(b"=")
    assert (params["code_challenge"], params["code_challenge_method"]) == (challenge.decode(), "S256")
    # As the Tesla app signs in: always Tesla's sign-in form.
    assert params["locale"] == "en" and params["prompt"] == "login"
    assert tesla_cloud.start_login().state != login.state


def test_parse_callback() -> None:
    url = "https://auth.tesla.com/void/callback?code=CODE&state=S1&issuer=x"
    assert tesla_cloud.parse_callback(url, "S1") == "CODE"
    assert tesla_cloud.parse_callback("code=CODE&state=S1", None) == "CODE"
    assert tesla_cloud.parse_callback("  BARECODE ", "S1") == "BARECODE"
    for text in ("", "not a code", "https://auth.tesla.com/void/callback?state=S1&code="):
        with pytest.raises(tesla_cloud.TeslaAuthError):
            tesla_cloud.parse_callback(text, "S1")
    with pytest.raises(tesla_cloud.TeslaAuthError, match="different sign-in"):
        tesla_cloud.parse_callback(url, "S2")


def test_is_refresh_token() -> None:
    assert tesla_cloud.is_refresh_token(" eyJ" + "a" * 300 + " ")
    assert not tesla_cloud.is_refresh_token("eyJshort")
    assert not tesla_cloud.is_refresh_token("https://x/?code=eyJ" + "a" * 300)


def _id_token(claims: dict) -> str:
    return f"h.{base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip('=')}.s"


async def test_refresh_login() -> None:
    sent = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append((str(request.url), json.loads(request.content)))
        return httpx.Response(200, json={"access_token": "a", "expires_in": 100})

    with tesla_http(answer):
        token = await tesla_cloud.refresh_login(" r ")
    # The pasted refresh token is kept when Tesla doesn't send a new one.
    assert (token["access_token"], token["refresh_token"]) == ("a", "r")
    assert sent == [("https://auth.tesla.com/oauth2/v3/token",
                     {"grant_type": "refresh_token", "client_id": "ownerapi", "refresh_token": "r"})]
    with tesla_http(lambda request: httpx.Response(401, json={"error": "invalid_grant"})), \
            pytest.raises(tesla_cloud.TeslaAuthError):
        await tesla_cloud.refresh_login("r")


async def test_exchange_code_and_email() -> None:
    sent = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"access_token": "a", "refresh_token": "r",
                                         "id_token": _id_token({"email": "a@b.c"})})

    with tesla_http(answer):
        token = await tesla_cloud.exchange_code("c", "v")
    assert (sent[0]["grant_type"], sent[0]["code"], sent[0]["code_verifier"]) == ("authorization_code", "c", "v")
    assert (token["access_token"], token["refresh_token"]) == ("a", "r")
    assert tesla_cloud.token_email(token) == "a@b.c"
    assert tesla_cloud.token_email({}) == ""
    with tesla_http(lambda request: httpx.Response(400, json={"error": "invalid_grant"})), \
            pytest.raises(tesla_cloud.TeslaAuthError):
        await tesla_cloud.exchange_code("c", "v")


def test_save_token_and_site(tmp_path) -> None:
    folder = tmp_path / "auth"
    tesla_cloud.save_token({"access_token": "at", "refresh_token": "rt"}, str(folder), "a@b.c")
    tesla_cloud.save_token({"access_token": "at2", "refresh_token": "rt2"}, str(folder), "d@e.f")
    path = folder / ".pypowerwall.auth"
    assert os.stat(path).st_mode & 0o777 == 0o600
    # The file pypowerwall's cloud mode reads; the first account is kept.
    cache = json.loads(path.read_text())
    assert cache["a@b.c"]["url"] == "https://auth.tesla.com/"
    assert cache["a@b.c"]["sso"]["refresh_token"] == "rt" and cache["d@e.f"]["sso"]["access_token"] == "at2"
    tesla_cloud.save_site(str(folder), 42)
    assert (folder / ".pypowerwall.site").read_text() == "42"


@pytest.mark.parametrize(("code", "resp", "error"), [
    (403, {}, tesla_cloud.TeslaRefused),
    (401, {}, tesla_cloud.TeslaAuthError),
    (404, {"error": "not found"}, tesla_cloud.TeslaCloudError),
    (200, "not json", tesla_cloud.TeslaCloudError),
])
async def test_owner_api_errors(code, resp, error) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(code, json=resp) if isinstance(resp, dict) else httpx.Response(code, text=resp)

    with tesla_http(answer), pytest.raises(error) as err:
        await tesla_cloud.energy_sites("token")
    assert err.value.status == code


async def test_energy_sites() -> None:
    products = {"response": [
        {"energy_site_id": 42, "gateway_id": DIN, "site_name": "Home"},
        {"energy_site_id": 43},
        {"vin": "5YJ3"},  # a car
    ]}
    sent = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append((request.method, str(request.url), request.headers["authorization"]))
        return httpx.Response(200, json=products)

    with tesla_http(answer):
        sites = await tesla_cloud.energy_sites("token")
    assert sites == [tesla_cloud.EnergySite(42, DIN, "Home"), tesla_cloud.EnergySite(43, "", "43")]
    assert sent == [("GET", f"{tesla_cloud.OWNER_API}/api/1/products", "Bearer token")]


def test_ensure_rsa_key_creates_once(tmp_path) -> None:
    folder = str(tmp_path / "keys")
    private_path, public_der = tesla_cloud.ensure_rsa_key(folder)
    assert os.stat(private_path).st_mode & 0o777 == 0o600
    # The second call reuses the key.
    assert tesla_cloud.ensure_rsa_key(folder) == (private_path, public_der)
    assert len(tesla_cloud.fingerprint(public_der)) == 64


def test_ensure_rsa_key_new_and_own_path(tmp_path) -> None:
    """A new key gets files of its own: the key in use isn't touched."""
    folder = str(tmp_path / "keys")
    first_path, first_der = tesla_cloud.ensure_rsa_key(folder)
    first_pem = Path(first_path).read_bytes()
    new_path, new_der = tesla_cloud.ensure_rsa_key(folder, first_path, new=True)
    assert new_path != first_path and new_der != first_der
    assert os.path.dirname(new_path) == folder and os.stat(new_path).st_mode & 0o777 == 0o600
    name = tesla_cloud.fingerprint(new_der)[:12]
    assert os.path.basename(new_path) == f"tedapi_rsa_private_{name}.pem"
    assert Path(first_path).read_bytes() == first_pem
    assert Path(folder, "tedapi_rsa_public.der").read_bytes() == first_der
    assert Path(folder, f"tedapi_rsa_public_{name}.der").read_bytes() == new_der
    # An entry's own key is used when its file exists; a missing one falls
    # back to the folder's first key.
    assert tesla_cloud.ensure_rsa_key(folder, new_path) == (new_path, new_der)
    assert tesla_cloud.ensure_rsa_key(folder, str(tmp_path / "gone.pem")) == (first_path, first_der)
    # Removing a key takes its public half; the other key stays. A key
    # outside the folder is the user's own file and is never removed.
    outside = tmp_path / "mine.pem"
    outside.write_bytes(first_pem)
    tesla_cloud.remove_key_files(folder, str(outside))
    assert outside.is_file()
    tesla_cloud.remove_key_files(folder, new_path)
    assert sorted(os.listdir(folder)) == ["tedapi_rsa_private.pem", "tedapi_rsa_public.der"]
    tesla_cloud.remove_key_files(folder, new_path)  # already gone: fine
    tesla_cloud.remove_key_files(folder, first_path)
    assert os.listdir(folder) == []


async def test_register_key_and_state() -> None:
    public_der = tesla_cloud.public_der_of(rsa.generate_private_key(public_exponent=65537, key_size=2048))
    listed = base64.b64encode(public_der).decode()
    sent = []

    def message(body: dict) -> dict:
        return {"response": {"message": {"Payload": {"Authorization": {"Message": body}}}}}

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append((str(request.url), json.loads(request.content)))
        if len(sent) == 1:
            return httpx.Response(200, json=message({"AddAuthorizedClientResponse": {"Client": {"State": 1}}}))
        # Another key (the Tesla app's) is verified already: not this key's state.
        return httpx.Response(200, json=message({"ListAuthorizedClientsResponse": {"Clients": [
            {"PublicKey": base64.b64encode(b"other").decode(), "State": 3},
            {"PublicKey": listed, "State": 2}]}}))

    with tesla_http(answer):
        assert await tesla_cloud.register_key(42, "token", public_der) == tesla_cloud.KEY_PENDING
        assert await tesla_cloud.key_state(42, "token", public_der) == tesla_cloud.KEY_TIMEOUT
    url, data = sent[0]
    assert url == f"{tesla_cloud.OWNER_API}/api/1/energy_sites/42/command"
    assert data["command_type"] == "grpc_command"
    request = data["command_properties"]["message"]["authorization"]["add_authorized_client_request"]
    assert (request["public_key"], request["description"]) == (listed, "Home Assistant")
    assert "list_authorized_clients_request" in sent[1][1]["command_properties"]["message"]["authorization"]


def test_redact_token_file(tmp_path) -> None:
    path = tmp_path / ".pypowerwall.auth"
    assert tesla_cloud.redact_token_file(str(path)) == {"present": False}
    path.write_text(json.dumps({"a@b.c": {"sso": {"expires_at": 123, "refresh_token": "secret"}}}))
    summary = tesla_cloud.redact_token_file(str(path))
    assert summary == {"present": True, "accounts": 1, "expires_at": [123]}
    assert "secret" not in json.dumps(summary)


def test_tesla_tls_is_capped_at_1_2() -> None:
    # Sign-in, token refresh and every Owner API call: aiopytedapi's client.
    assert tesla_cloud.tesla.tesla_ssl_context().maximum_version == ssl.TLSVersion.TLSv1_2
    assert tesla_cloud.tesla.tesla_ssl_context().verify_mode == ssl.CERT_REQUIRED


async def test_tesla_calls_use_the_library_client() -> None:
    """Every call to Tesla goes through a client aiopytedapi builds with its
    own settings (HTTP/2, TLS 1.2 at most), closed afterwards."""
    clients = []
    answer = {"access_token": "a", "refresh_token": "r", "response": []}

    async def open_client(**kwargs):
        assert kwargs == {}
        clients.append(httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=answer))))
        return clients[-1]

    public_der = tesla_cloud.public_der_of(rsa.generate_private_key(public_exponent=65537, key_size=2048))
    with patch("aiopytedapi.cloud.open_client", open_client):
        await tesla_cloud.refresh_login("r")
        await tesla_cloud.exchange_code("c", "v")
        await tesla_cloud.energy_sites("t")
        await tesla_cloud.register_key(42, "t", public_der)
        await tesla_cloud.key_state(42, "t", public_der)
    assert len(clients) == 5 and all(client.is_closed for client in clients)
