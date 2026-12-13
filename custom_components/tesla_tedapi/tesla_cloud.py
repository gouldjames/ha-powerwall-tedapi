"""Tesla account login and v1r key registration, used by the config flow.

The calls to Tesla are aiopytedapi.cloud's, awaited: HTTP/2, which Tesla
requires, and TLS 1.2 at most (Tesla fingerprints the TLS handshake that
mints a token: tokens minted with some TLS 1.3 handshakes are refused by the
Owner API with HTTP 403). The file helpers are blocking and run in the
executor."""
from __future__ import annotations

from collections.abc import AsyncIterator
import contextlib
from dataclasses import dataclass
import hashlib
import json
import os
from typing import Any

from aiopytedapi import cloud as tesla
from aiopytedapi.cloud import KEY_PENDING, KEY_REMOVED, KEY_TIMEOUT, KEY_VERIFIED  # noqa: F401

from .const import AUTH_FILE, SITE_FILE

OWNER_API = tesla.OWNER_API_BASE
# Tesla relays a key registration to the gateway before it answers.
OWNER_API_TIMEOUT = 30.0


# A Tesla account or Owner API call failed; `status` is the HTTP status, if
# Tesla answered.
TeslaCloudError = tesla.CloudError
# The login code or token was rejected.
TeslaAuthError = tesla.CloudAuthError
# Signed in, but the Owner API refuses the token (HTTP 403). Tesla does this
# for tokens whose sign-in was made in a normal browser.
TeslaRefused = tesla.CloudTokenRejectedError

# The sign-in link, with `code_verifier` and `state` to finish it.
LoginStart = tesla.LoginRequest


@dataclass
class EnergySite:
    site_id: int
    din: str
    name: str


# Added to the login URL, as the Tesla app's own sign-in does: prompt=login
# always shows Tesla's sign-in form instead of reusing a browser session.
# Codes from links without it got 403 from the Owner API in testing
# (2026-10-30), while the same steps with it got 200.
LOGIN_URL_EXTRA = {"locale": "en", "prompt": "login"}


@contextlib.asynccontextmanager
async def _client() -> AsyncIterator[Any]:
    """An HTTP client for Tesla (built in a worker thread), closed afterwards."""
    client = await tesla.open_client()
    try:
        yield client
    finally:
        await client.aclose()


@contextlib.asynccontextmanager
async def _owner_api(token: str) -> AsyncIterator[tesla.OwnerApi]:
    """The Owner API with an access token, which isn't refreshed here."""
    async with _client() as client:
        yield tesla.OwnerApi(client, token, timeout=OWNER_API_TIMEOUT)


def start_login() -> LoginStart:
    """Build the Tesla login URL (OAuth PKCE, same client as the Tesla app).
    No network."""
    return tesla.build_auth_url(extra_params=LOGIN_URL_EXTRA)


def parse_callback(text: str, expected_state: str | None) -> str:
    """Pull the authorization code out of a pasted callback URL (or a bare code)."""
    return tesla.parse_callback(text, expected_state)


def is_refresh_token(text: str) -> bool:
    """A pasted Tesla refresh token (a long JWT) rather than a callback URL
    or an authorization code."""
    text = text.strip()
    return text.startswith("eyJ") and len(text) > 200 and "code=" not in text


async def refresh_login(refresh_token: str) -> dict[str, Any]:
    """Tokens from a refresh token made by an app-style sign-in (for example
    the Auth app for Tesla). The Owner API keeps accepting tokens refreshed
    from such a sign-in, unlike one made in a normal browser."""
    async with _client() as client:
        return (await tesla.refresh_access_token(client, refresh_token)).to_dict()


async def exchange_code(code: str, code_verifier: str) -> dict[str, Any]:
    """Swap the authorization code for tokens."""
    async with _client() as client:
        return (await tesla.exchange_code(client, code, code_verifier)).to_dict()


def token_email(token_data: dict[str, Any]) -> str:
    """Account email from the id_token (no network)."""
    return tesla.email_from_token(token_data.get("id_token") or "")


def save_token(token_data: dict[str, Any], authpath: str, email: str) -> None:
    """Write the token cache the cloud backup reads (.pypowerwall.auth, the
    file pypowerwall's cloud mode uses), keeping its other accounts."""
    tesla.save_token(os.path.join(authpath, AUTH_FILE), email, token_data)


def save_site(authpath: str, site_id: int) -> None:
    """Pin cloud mode to this site (.pypowerwall.site)."""
    tesla.write_site_file(os.path.join(authpath, SITE_FILE), site_id)


def same_folder(a: str, b: str) -> bool:
    return os.path.realpath(a) == os.path.realpath(b)


def forget_account(authpath: str, email: str, others: list[tuple[str, str]]) -> bool:
    """Remove a Tesla account's tokens from the token cache in authpath
    (.pypowerwall.auth), when an entry stops using it.

    others: (authpath, email) of the other entries with a Tesla account. An
    account another entry uses in the same folder is kept. The cache file is
    deleted once no account is left in it, and the site pin
    (.pypowerwall.site) once no other entry uses the folder. A cache that
    can't be read is left as it is. Returns whether tokens were removed."""
    sharing = [o_email for o_path, o_email in others if same_folder(o_path, authpath)]
    if not sharing:
        try:
            os.remove(os.path.join(authpath, SITE_FILE))
        except FileNotFoundError:
            pass
    wanted = email.strip().casefold()
    if not wanted or any(o_email.strip().casefold() == wanted for o_email in sharing):
        return False
    path = os.path.join(authpath, AUTH_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            cache = json.load(f)
    except (OSError, ValueError):
        return False
    if not isinstance(cache, dict):
        return False
    kept = {name: value for name, value in cache.items() if str(name).strip().casefold() != wanted}
    if len(kept) == len(cache):
        return False
    if not kept:
        os.remove(path)
        return True
    # A new file, owner-only from the start, put in place in one step.
    tmp = f"{path}.tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(kept, f, indent=2)
    os.replace(tmp, path)
    return True


async def energy_sites(token: str) -> list[EnergySite]:
    async with _owner_api(token) as api:
        return [EnergySite(site.site_id, site.din, site.name) for site in await api.energy_sites()]


def public_der_of(key: Any) -> bytes:
    """The public key as the Powerwall takes it (PKCS#1 DER)."""
    from cryptography.hazmat.primitives import serialization  # noqa: PLC0415

    return key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.PKCS1)


def key_paths(folder: str, public_der: bytes | None = None) -> tuple[str, str]:
    """(private key path, public key path) in the folder: the first key's
    files, or with public_der a key's own files, named after the start of its
    fingerprint."""
    from .const import (  # noqa: PLC0415
        KEY_NAME_LENGTH,
        RSA_KEY_FILE,
        RSA_KEY_FILE_FORMAT,
        RSA_PUBLIC_KEY_FILE,
        RSA_PUBLIC_KEY_FILE_FORMAT,
    )

    if public_der is None:
        return os.path.join(folder, RSA_KEY_FILE), os.path.join(folder, RSA_PUBLIC_KEY_FILE)
    name = fingerprint(public_der)[:KEY_NAME_LENGTH]
    return (os.path.join(folder, RSA_KEY_FILE_FORMAT.format(name)),
            os.path.join(folder, RSA_PUBLIC_KEY_FILE_FORMAT.format(name)))


def write_private_key(path: str, pem: bytes) -> None:
    """Write a private key with owner-only permissions."""
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(pem)


def remove_key_files(folder: str, private_path: str) -> None:
    """Remove a key this integration keeps in its folder, with its public
    half. A key anywhere else is the user's own file and stays."""
    if os.path.dirname(os.path.abspath(private_path)) != os.path.abspath(folder):
        return
    paths = [private_path]
    try:
        with open(private_path, "rb") as f:
            from cryptography.hazmat.primitives import serialization  # noqa: PLC0415

            public_der = public_der_of(serialization.load_pem_private_key(f.read(), password=None))
        default_private, default_public = key_paths(folder)
        paths.append(default_public if os.path.abspath(private_path) == os.path.abspath(default_private)
                     else key_paths(folder, public_der)[1])
    except (OSError, ValueError, TypeError):
        pass
    for path in paths:
        try:
            os.remove(path)
        except OSError:
            pass


def ensure_rsa_key(folder: str, path: str | None = None, *, new: bool = False) -> tuple[str, bytes]:
    """Return (private key path, public key DER).

    Without `new`: the key at `path` (an entry's own key) when that file
    exists, else the folder's first key, creating an RSA-4096 pair there if
    there is none.
    With `new`: always another key, in files of its own. No existing key file
    is touched, so a key in use keeps working until the new one is confirmed
    and the entry is switched to it."""
    from cryptography.hazmat.primitives import serialization  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: PLC0415

    os.makedirs(folder, exist_ok=True)
    private_path, public_path = key_paths(folder)
    if not new and path and os.path.isfile(path):
        private_path = path
    if not new and os.path.isfile(private_path):
        with open(private_path, "rb") as f:
            key = serialization.load_pem_private_key(f.read(), password=None)
        public_der = public_der_of(key)
        if os.path.abspath(private_path) != os.path.abspath(key_paths(folder)[0]):
            public_path = key_paths(folder, public_der)[1]
    else:
        key = rsa.generate_private_key(public_exponent=65537, key_size=4096)
        public_der = public_der_of(key)
        if new:
            private_path, public_path = key_paths(folder, public_der)
        write_private_key(private_path, key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        ))
    with open(public_path, "wb") as f:
        f.write(public_der)
    return private_path, public_der


def fingerprint(public_der: bytes) -> str:
    return hashlib.sha256(public_der).hexdigest()


async def register_key(site_id: int, token: str, public_der: bytes) -> int | None:
    """Ask the gateway to trust this key. Returns the key state, if reported.

    Registering the same key again reopens an expired verification window."""
    async with _owner_api(token) as api:
        return await tesla.register_key(api, site_id, public_der, description="Home Assistant")


async def key_state(site_id: int, token: str, public_der: bytes) -> int | None:
    """Current state of this key in the gateway's authorized-client list."""
    async with _owner_api(token) as api:
        return await tesla.key_state(api, site_id, public_der)


def redact_token_file(path: str) -> dict[str, Any]:
    """Summary of a token cache for diagnostics, without secrets."""
    try:
        with open(path, encoding="utf-8") as f:
            cache = json.load(f)
    except (OSError, ValueError):
        return {"present": False}
    return {
        "present": True,
        "accounts": len(cache),
        "expires_at": [v.get("sso", {}).get("expires_at") for v in cache.values()],
    }
