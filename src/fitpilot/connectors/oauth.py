"""OAuth 2.0 for the API connectors: a one-time browser sign-in on this machine,
then silent token refresh. Tokens are stored in FITPILOT_HOME/tokens.json with
owner-only permissions and are never written anywhere else."""

from __future__ import annotations

import json
import os
import secrets
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import httpx

from .. import config
from .base import ConnectorError

REDIRECT_PORT = 8765
REDIRECT_URI = f"http://127.0.0.1:{REDIRECT_PORT}/callback"


@dataclass
class Provider:
    name: str
    auth_url: str
    token_url: str
    scopes: list[str]
    client_id_env: str
    client_secret_env: str
    scope_separator: str = " "
    extra_auth_params: dict[str, str] = field(default_factory=dict)

    def credentials(self) -> tuple[str, str]:
        client_id = os.environ.get(self.client_id_env, "")
        secret = os.environ.get(self.client_secret_env, "")
        if not client_id or not secret:
            raise ConnectorError(
                f"{self.name} is not configured: set {self.client_id_env} and {self.client_secret_env}."
            )
        return client_id, secret


def _load() -> dict[str, Any]:
    path = config.tokens_path()
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def _save(provider: str, token: dict[str, Any]) -> None:
    data = _load()
    data[provider] = token
    path = config.tokens_path()
    path.write_text(json.dumps(data, indent=2))
    try:
        path.chmod(0o600)
    except OSError:
        pass


def is_authorized(provider: Provider) -> bool:
    return provider.name in _load()


def _normalise(token: dict[str, Any], previous: dict[str, Any] | None = None) -> dict[str, Any]:
    out = dict(previous or {})
    out.update({k: v for k, v in token.items() if v is not None})
    if "expires_at" not in token and "expires_in" in token:
        out["expires_at"] = int(time.time()) + int(token["expires_in"])
    return out


def authorize(provider: Provider, open_browser: bool = True) -> str:
    """Run the sign-in flow. Blocks until the browser redirects back."""
    client_id, secret = provider.credentials()
    state = secrets.token_urlsafe(16)
    params = {
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": provider.scope_separator.join(provider.scopes),
        "state": state,
        **provider.extra_auth_params,
    }
    url = f"{provider.auth_url}?{urllib.parse.urlencode(params)}"
    received: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            received.update({k: v[0] for k, v in query.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<h3>FitPilot is connected. You can close this tab.</h3>")

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", REDIRECT_PORT), Handler)
    print(f"Open this link to connect {provider.name}:\n{url}\n")
    if open_browser:
        webbrowser.open(url)
    try:
        while "code" not in received and "error" not in received:
            server.handle_request()
    finally:
        server.server_close()
    if received.get("error"):
        raise ConnectorError(f"Sign-in was refused: {received['error']}")
    if received.get("state") != state:
        raise ConnectorError("Sign-in response did not match this request (state mismatch).")

    response = httpx.post(
        provider.token_url,
        data={
            "client_id": client_id, "client_secret": secret, "code": received["code"],
            "grant_type": "authorization_code", "redirect_uri": REDIRECT_URI,
        },
        timeout=30,
    )
    if response.status_code >= 400:
        raise ConnectorError(f"Token exchange failed ({response.status_code}): {response.text[:300]}")
    _save(provider.name, _normalise(response.json()))
    return f"{provider.name} connected. Tokens saved to {config.tokens_path()}."


def access_token(provider: Provider, client: httpx.Client | None = None, force_refresh: bool = False) -> str:
    """A valid access token, refreshed when it has under a minute left."""
    token = _load().get(provider.name)
    if not token:
        raise ConnectorError(
            f"{provider.name} is not connected yet. Run: fitpilot auth {provider.name}"
        )
    if not force_refresh and token.get("expires_at", 0) - time.time() > 60:
        return token["access_token"]
    if not token.get("refresh_token"):
        raise ConnectorError(f"{provider.name} sign-in has expired. Run: fitpilot auth {provider.name}")
    client_id, secret = provider.credentials()
    post = client.post if client else httpx.post
    response = post(
        provider.token_url,
        data={
            "client_id": client_id, "client_secret": secret,
            "grant_type": "refresh_token", "refresh_token": token["refresh_token"],
        },
        timeout=30,
    )
    if response.status_code >= 400:
        raise ConnectorError(
            f"{provider.name} token refresh failed ({response.status_code}). "
            f"Run: fitpilot auth {provider.name}"
        )
    token = _normalise(response.json(), previous=token)
    _save(provider.name, token)
    return token["access_token"]
